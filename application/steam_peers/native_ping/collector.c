/* Native elevated ping collector, protocol v1. Used by the Store advanced
   measurement flow alongside the Steam reader. No endpoint, packet, or token
   is logged. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <appmodel.h>
#include <evntrace.h>
#include <evntcons.h>
#include <bcrypt.h>
#include <stdint.h>
#include "native_etw_ping_ingest.h"
#include "protocol.h"
#include "recovery_validation.h"

#define PARENT_TIMEOUT_MS 15000u
#define WRITE_TIMEOUT_MS 5000u
#define TRACE_START_TIMEOUT_MS 10000u
#define TRACE_STOP_TIMEOUT_MS 8000u
#define TRACE_RECOVER_TIMEOUT_MS 10000u
#define PIPE_BASE_LEN 42u

typedef struct {
    NativePingContext ping;
    ProtocolTable table;
    uint64_t seq;
    HANDLE parent, data, command, pump;
    TRACEHANDLE session, consumer;
    TraceProperties trace;
    WCHAR session_name[128];
    GUID session_guid;
    ULONG stop_result;
} Collector;
static Collector app;
#ifdef PING_FLIGHT_DIAGNOSTIC
/* Build-time proof consumed by the Store artifact checker. Volatile keeps the
   marker in the binary; it does not contain any runtime or user data. */
static volatile const char flight_build_marker[] = "TRACKER_PING_FLIGHT_NATIVE_V1";
#endif

static size_t wlen(const WCHAR *s) { size_t n=0; while(s[n])n++; return n; }
static int parse_u32(const WCHAR *s, DWORD *out) {
    uint64_t v=0; if(!*s)return 0;
    while(*s) { if(*s<L'0'||*s>L'9')return 0; v=v*10+(unsigned)(*s++-L'0'); if(v>0xffffffffu)return 0; }
    if(!v)return 0; *out=(DWORD)v; return 1;
}
static int parse_time(const WCHAR *s, uint64_t *out) {
    uint64_t v=0; unsigned n=0,d;
    while(*s) { if(*s>=L'0'&&*s<=L'9')d=(unsigned)(*s-L'0');
        else if(*s>=L'a'&&*s<=L'f')d=(unsigned)(*s-L'a'+10);
        else if(*s>=L'A'&&*s<=L'F')d=(unsigned)(*s-L'A'+10); else return 0;
        if(++n>16)return 0; v=(v<<4)|d; s++; }
    if(n!=16||!v)return 0; *out=v; return 1;
}
/* argv values have no quoting, spaces or embedded paths. The executable
   itself may be quoted by ShellExecuteEx. */
static int parse_nonce(const WCHAR *nonce) {
    size_t i; int nonzero=0;if(wlen(nonce)!=32)return 0;
    for(i=0;i<32;i++) {
        if(!((nonce[i]>=L'0'&&nonce[i]<=L'9')||(nonce[i]>=L'a'&&nonce[i]<=L'f')))return 0;
        if(nonce[i]!=L'0')nonzero=1;
    }
    /* GUID_NULL would cause ETW to generate a different session GUID and
       make later identity-checked recovery impossible. */
    return nonzero;
}
static int parse_args(DWORD *pid, uint64_t *created, WCHAR *pipe_name,
                      WCHAR *old_nonce, DWORD *old_pid, uint64_t *old_created) {
    const WCHAR *s=GetCommandLineW(), *p; WCHAR args[6][64]; size_t i,n,count=0;
    if(*s==L'"') { s++; while(*s && *s!=L'"')s++; if(*s++!=L'"')return 0; }
    else { while(*s && *s!=L' ' && *s!=L'\t')s++; }
    while(*s && count<6) {
        while(*s==L' '||*s==L'\t')s++; n=0;
        if(!*s)break;
        while(*s && *s!=L' ' && *s!=L'\t') { if(n>=63 || *s==L'"')return 0; args[count][n++]=*s++; }
        if(!n)return 0; args[count][n]=0;count++;
    }
    while(*s==L' '||*s==L'\t')s++; if(*s)return 0;
    if((count!=3&&count!=6)||!parse_u32(args[0],pid)||!parse_time(args[1],created)||wlen(args[2])!=PIPE_BASE_LEN)return 0;
    p=L"EldenPing-"; for(i=0;i<10;i++)if(args[2][i]!=p[i])return 0;
    if(!parse_nonce(args[2]+10))return 0;
    for(i=0;i<=PIPE_BASE_LEN;i++)pipe_name[i]=args[2][i];
    old_nonce[0]=0;*old_pid=0;*old_created=0;
    if(count==6) {
        if(!parse_nonce(args[3])||!parse_u32(args[4],old_pid)||!parse_time(args[5],old_created))return 0;
        if(*old_pid==*pid||*old_pid==GetCurrentProcessId())return 0;
        for(i=0;i<=32;i++)old_nonce[i]=args[3][i];
        for(i=0;i<32;i++)if(old_nonce[i]!=pipe_name[i+10])break;
        if(i==32)return 0;
    }
    return 1;
}
static int verify_parent(DWORD pid,uint64_t created) {
    HANDLE parent_token=NULL,self_token=NULL; FILETIME a,b,c,d; DWORD actual,own,size;
    union { void *alignment; BYTE bytes[512]; } parent_user,self_user;
    TOKEN_USER *p=(TOKEN_USER*)parent_user.bytes,*s=(TOKEN_USER*)self_user.bytes;
    if(pid==GetCurrentProcessId())return 0;
    app.parent=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,pid); if(!app.parent)return 0;
    if(WaitForSingleObject(app.parent,0)!=WAIT_TIMEOUT || !GetProcessTimes(app.parent,&a,&b,&c,&d))return 0;
    if((((uint64_t)a.dwHighDateTime<<32)|a.dwLowDateTime)!=created)return 0;
    if(!ProcessIdToSessionId(pid,&actual)||!ProcessIdToSessionId(GetCurrentProcessId(),&own)||actual!=own)return 0;
    if(!OpenProcessToken(app.parent,TOKEN_QUERY,&parent_token)||!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&self_token))goto fail;
    if(!GetTokenInformation(parent_token,TokenUser,p,sizeof(parent_user),&size)||
       !GetTokenInformation(self_token,TokenUser,s,sizeof(self_user),&size)||!EqualSid(p->User.Sid,s->User.Sid))goto fail;
    CloseHandle(parent_token); CloseHandle(self_token); return 1;
fail:
    if(parent_token)CloseHandle(parent_token); if(self_token)CloseHandle(self_token); return 0;
}
static HANDLE open_pipe(const WCHAR *base, int command, DWORD pid) {
    WCHAR path[96]; size_t i,n=0; const WCHAR *prefix=L"\\\\.\\pipe\\",*suffix=L"-cmd"; HANDLE h; ULONG server;
    for(i=0;prefix[i];i++)path[n++]=prefix[i]; for(i=0;base[i];i++)path[n++]=base[i];
    if(command)for(i=0;suffix[i];i++)path[n++]=suffix[i]; path[n]=0;
    h=CreateFileW(path,command?GENERIC_READ:GENERIC_WRITE,0,NULL,OPEN_EXISTING,
                  FILE_FLAG_OVERLAPPED|SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION,NULL);
    if(h==INVALID_HANDLE_VALUE)return NULL;
    if(!GetNamedPipeServerProcessId(h,&server)||server!=pid||WaitForSingleObject(app.parent,0)!=WAIT_TIMEOUT){CloseHandle(h);return NULL;}
    return h;
}
/* One operation at a time per pipe. Parent death or a 15s missing heartbeat
   cancels pending I/O. No buffers or OVERLAPPED live past cancellation. */
static int transfer(HANDLE pipe,void *buffer,DWORD length,int writing,DWORD timeout) {
    BYTE *cursor=(BYTE*)buffer; DWORD amount,done,wait; OVERLAPPED ov; HANDLE handles[3]; BOOL started;
    while(length) {
        ZeroMemory(&ov,sizeof(ov)); ov.hEvent=CreateEventW(NULL,TRUE,FALSE,NULL); if(!ov.hEvent)return 0;
        started=writing?WriteFile(pipe,cursor,length,&amount,&ov):ReadFile(pipe,cursor,length,&amount,&ov);
        if(!started && GetLastError()!=ERROR_IO_PENDING){CloseHandle(ov.hEvent);return 0;}
        handles[0]=ov.hEvent; handles[1]=app.parent; handles[2]=app.pump;
        wait=WaitForMultipleObjects(app.pump?3:2,handles,FALSE,timeout);
        if(wait!=WAIT_OBJECT_0) {
            CancelIoEx(pipe,&ov);
            /* Do not release an OVERLAPPED buffer while cancellation still
               owns it. If the OS cannot complete cancellation, terminate;
               the persisted marker deliberately retains cleanup work. */
            if(WaitForSingleObject(ov.hEvent,WRITE_TIMEOUT_MS)!=WAIT_OBJECT_0)ExitProcess(5);
            GetOverlappedResult(pipe,&ov,&done,FALSE);CloseHandle(ov.hEvent);return 0;
        }
        if(!GetOverlappedResult(pipe,&ov,&done,FALSE)||!done||done>length){CloseHandle(ov.hEvent);return 0;}
        CloseHandle(ov.hEvent); cursor+=done; length-=done;
    }
    return 1;
}
static int send_frame(uint16_t type,uint64_t seq,const uint8_t *payload,uint32_t length) {
    uint8_t frame[FRAME_LIMIT]; if(length>FRAME_LIMIT-FRAME_HEADER)return 0;
    write_header(frame,type,length,seq); if(length)memcpy(frame+FRAME_HEADER,payload,length);
    return transfer(app.data,frame,FRAME_HEADER+length,1,WRITE_TIMEOUT_MS);
}
static void send_error(uint32_t code) { uint8_t payload[4]; write32(payload,code); send_frame(MSG_ERROR,app.seq,payload,4); }
static void copy_w(WCHAR *d,const WCHAR *s){while((*d++=*s++));}
static void append_w(WCHAR *d,const WCHAR *s){while(*d)d++;copy_w(d,s);}
/* Session names are scoped to the verified user's SID as well as a fresh
   128-bit nonce. The hash is an identifier, not a credential. */
static int identity_for_nonce(const WCHAR *nonce,WCHAR *name,GUID *guid) {
    HANDLE token=NULL; BCRYPT_ALG_HANDLE alg=NULL; BCRYPT_HASH_HANDLE hash=NULL;
    union { void *alignment; BYTE bytes[512]; } user_buffer;
    TOKEN_USER *user=(TOKEN_USER*)user_buffer.bytes; BYTE digest[32],*object=NULL,*guid_bytes=(BYTE*)guid;
    DWORD size; ULONG object_size=0,actual=0; size_t i; int ok=0; WCHAR tag[33];
    const WCHAR hex[]=L"0123456789abcdef";
    if(wlen(nonce)!=32 || !OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&token))goto done;
    if(!GetTokenInformation(token,TokenUser,user,sizeof(user_buffer),&size))goto done;
    if(BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,NULL,0)<0)goto done;
    if(BCryptGetProperty(alg,BCRYPT_OBJECT_LENGTH,(PUCHAR)&object_size,sizeof(object_size),&actual,0)<0 ||
       actual!=sizeof(object_size)||!object_size||object_size>65536)goto done;
    object=(BYTE*)HeapAlloc(GetProcessHeap(),0,object_size);if(!object)goto done;
    if(BCryptCreateHash(alg,&hash,object,object_size,NULL,0,0)<0 ||
       BCryptHashData(hash,(PUCHAR)user->User.Sid,GetLengthSid(user->User.Sid),0)<0 ||
       BCryptFinishHash(hash,digest,sizeof(digest),0)<0)goto done;
    for(i=0;i<16;i++){tag[i*2]=hex[digest[i]>>4];tag[i*2+1]=hex[digest[i]&15];}
    tag[32]=0;
    for(i=0;i<16;i++) {
        WCHAR a=nonce[i*2],b=nonce[i*2+1]; unsigned hi,lo;
        if(!((a>=L'0'&&a<=L'9')||(a>=L'a'&&a<=L'f'))||!((b>=L'0'&&b<=L'9')||(b>=L'a'&&b<=L'f')))goto done;
        hi=(unsigned)(a<=L'9'?a-L'0':a-L'a'+10);lo=(unsigned)(b<=L'9'?b-L'0':b-L'a'+10);
        guid_bytes[i]=(BYTE)((hi<<4)|lo);
    }
    copy_w(name,L"EldenTracker-PingNative-");append_w(name,tag);append_w(name,L"-");append_w(name,nonce);ok=1;
done:
    if(hash)BCryptDestroyHash(hash);if(object)HeapFree(GetProcessHeap(),0,object);
    if(alg)BCryptCloseAlgorithmProvider(alg,0);if(token)CloseHandle(token);return ok;
}
static DWORD WINAPI pump_proc(LPVOID context){ TRACEHANDLE h=(TRACEHANDLE)(ULONG_PTR)context;return ProcessTrace(&h,1,NULL,NULL); }
static int start_trace(void) {
    EVENT_TRACE_LOGFILEW log; ULONG status;
    ZeroMemory(&app.trace,sizeof(app.trace));app.trace.props.Wnode.BufferSize=sizeof(app.trace);
    app.trace.props.Wnode.Guid=app.session_guid;
    app.trace.props.Wnode.Flags=WNODE_FLAG_TRACED_GUID;app.trace.props.Wnode.ClientContext=1;
    app.trace.props.LogFileMode=EVENT_TRACE_REAL_TIME_MODE|EVENT_TRACE_SYSTEM_LOGGER_MODE|EVENT_TRACE_STOP_ON_HYBRID_SHUTDOWN;
    app.trace.props.EnableFlags=EVENT_TRACE_FLAG_NETWORK_TCPIP;app.trace.props.LoggerNameOffset=sizeof(EVENT_TRACE_PROPERTIES);
    copy_w(app.trace.name,app.session_name);
    status=StartTraceW(&app.session,app.session_name,&app.trace.props);if(status!=ERROR_SUCCESS){app.session=0;return 0;}
    ZeroMemory(&log,sizeof(log));log.LoggerName=app.session_name;log.Context=&app.ping;
    log.ProcessTraceMode=PROCESS_TRACE_MODE_REAL_TIME|PROCESS_TRACE_MODE_EVENT_RECORD;log.EventRecordCallback=native_ping_ingest;
    app.consumer=OpenTraceW(&log);if(app.consumer==INVALID_PROCESSTRACE_HANDLE)return 0;
    app.pump=CreateThread(NULL,0,pump_proc,(void*)(ULONG_PTR)app.consumer,0,NULL);if(!app.pump)return 0;
    return WaitForSingleObject(app.pump,0)==WAIT_TIMEOUT;
}
static DWORD WINAPI start_proc(LPVOID ignored){(void)ignored;return start_trace()?0:1;}
static DWORD WINAPI stop_proc(LPVOID ignored){(void)ignored;app.trace.props.LogFileNameOffset=0;
    app.stop_result=ControlTraceW(app.session,NULL,&app.trace.props,EVENT_TRACE_CONTROL_STOP);return 0;}
typedef struct { WCHAR nonce[33]; DWORD pid; uint64_t created; int ok; } Recovery;
static int old_process_stopped(DWORD pid,uint64_t created) {
    HANDLE process; FILETIME a,b,c,d; DWORD result; uint64_t actual;
    process=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,pid);
    if(!process)return GetLastError()==ERROR_INVALID_PARAMETER;
    if(!GetProcessTimes(process,&a,&b,&c,&d)){CloseHandle(process);return 0;}
    actual=((uint64_t)a.dwHighDateTime<<32)|a.dwLowDateTime;
    result=WaitForSingleObject(process,0);CloseHandle(process);
    if(actual!=created)return 1; /* PID reuse: the original process is gone. */
    return result==WAIT_OBJECT_0;
}
static ULONG query_session(const WCHAR *name,TraceProperties *p) {
    ZeroMemory(p,sizeof(*p));p->props.Wnode.BufferSize=sizeof(*p);
    p->props.LoggerNameOffset=sizeof(EVENT_TRACE_PROPERTIES);
    p->props.LogFileNameOffset=(ULONG)offsetof(TraceProperties,logfile);
    return ControlTraceW(0,name,&p->props,EVENT_TRACE_CONTROL_QUERY);
}
static DWORD WINAPI recover_proc(LPVOID context) {
    Recovery *request=(Recovery*)context;WCHAR name[128];GUID expected;TraceProperties query;ULONG status;
    TRACEHANDLE handle;int i;
    if(!old_process_stopped(request->pid,request->created)||!identity_for_nonce(request->nonce,name,&expected))return 1;
    status=query_session(name,&query);
    if(status==ERROR_WMI_INSTANCE_NOT_FOUND){request->ok=1;return 0;}
    if(status!=ERROR_SUCCESS||!expected_session(&query,&expected))return 1;
    handle=(TRACEHANDLE)query.props.Wnode.HistoricalContext;
    if(!handle)return 1;
    query.props.LogFileNameOffset=0;query.props.Wnode.Flags=WNODE_FLAG_TRACED_GUID;
    status=ControlTraceW(handle,NULL,&query.props,EVENT_TRACE_CONTROL_STOP);
    if(status!=ERROR_SUCCESS&&status!=ERROR_WMI_INSTANCE_NOT_FOUND&&status!=ERROR_MORE_DATA&&status!=ERROR_ACTIVE_CONNECTIONS)return 1;
    for(i=0;i<20;i++) {
        status=query_session(name,&query);
        if(status==ERROR_WMI_INSTANCE_NOT_FOUND){request->ok=1;return 0;}
        if(status!=ERROR_SUCCESS||!expected_session(&query,&expected))return 1;
        Sleep(100);
    }
    return 1;
}
static int stop_trace(void) {
    HANDLE stopper=NULL; int ok=1;
    if(app.session){stopper=CreateThread(NULL,0,stop_proc,NULL,0,NULL);if(!stopper)return 0;
        if(WaitForSingleObject(stopper,TRACE_STOP_TIMEOUT_MS)!=WAIT_OBJECT_0){CloseHandle(stopper);return 0;}
        CloseHandle(stopper);if(app.stop_result!=ERROR_SUCCESS)ok=0; app.session=0;}
    if(app.consumer!=INVALID_PROCESSTRACE_HANDLE){ULONG status=CloseTrace(app.consumer);
        if(status!=ERROR_SUCCESS&&status!=ERROR_CTX_CLOSE_PENDING)ok=0;app.consumer=INVALID_PROCESSTRACE_HANDLE;}
    if(app.pump){if(WaitForSingleObject(app.pump,TRACE_STOP_TIMEOUT_MS)!=WAIT_OBJECT_0)ok=0;CloseHandle(app.pump);app.pump=NULL;}
    return ok;
}
static int start_owned_trace(void) {
    HANDLE worker=CreateThread(NULL,0,start_proc,NULL,0,NULL), handles[2];
    DWORD result,wait;
    if(!worker){send_error(2);return 0;}
    handles[0]=worker;handles[1]=app.parent;
    wait=WaitForMultipleObjects(2,handles,FALSE,TRACE_START_TIMEOUT_MS);
    if(wait!=WAIT_OBJECT_0){
        /* Never stop concurrently with an unfinished start. The durable
           marker lets the next collector verify this exact session. */
        send_error(4);CloseHandle(worker);ExitProcess(3);
    }
    if(!GetExitCodeThread(worker,&result))result=1;
    CloseHandle(worker);
    if(result){send_error(2);return 0;}
    return 1;
}
static int stop_owned_trace(void) {
    TraceProperties query;
    return stop_trace() && query_session(app.session_name,&query)==ERROR_WMI_INSTANCE_NOT_FOUND;
}
static int run_protocol(void) {
    uint8_t frame[FRAME_LIMIT],header[FRAME_HEADER];ProtocolHeader h;ProtocolTable next;size_t bytes;
    int paused=0;
#ifdef PING_FLIGHT_DIAGNOSTIC
    uint8_t diagnostic[48];
#endif
    if(!send_frame(MSG_READY,0,NULL,0))return 0;
    for(;;) {
        if(!transfer(app.command,header,FRAME_HEADER,0,PARENT_TIMEOUT_MS))return 1;
        if(!parse_header(header,sizeof(header),&h)){send_error(1);return 0;}
        if(h.length && !transfer(app.command,frame,h.length,0,PARENT_TIMEOUT_MS))return 1;
        if(h.type==MSG_STOP && h.length==0 && h.seq==app.seq)return 1;
        if(valid_trace_switch(&h,app.seq,app.table.count,paused)){
            /* Keep only the authenticated pipes and recovery identity between
               games. Empty QUERY replies still check parent/child liveness. */
            if(paused){
                if(!start_owned_trace())return 0;
            } else if(!stop_owned_trace()){
                /* An outstanding stop may still own the trace structures. */
                send_error(3);ExitProcess(2);
            }
            paused=!paused;
            continue;
        }
        if(!paused && h.type==MSG_TABLE && h.seq>app.seq && parse_table(frame,h.length,&next) && table_tokens_consistent(&app.table,&next)){
            AcquireSRWLockExclusive(&app.ping.lock);apply_table(&app.ping.state,&app.table,&next);app.table=next;app.seq=h.seq;
            ReleaseSRWLockExclusive(&app.ping.lock);continue;
        }
        if(h.type==MSG_QUERY && h.length==0 && app.seq && h.seq==app.seq){
            AcquireSRWLockExclusive(&app.ping.lock);bytes=write_snapshot(frame,app.seq,&app.table,&app.ping.state);
#ifdef PING_FLIGHT_DIAGNOSTIC
            write64(diagnostic,app.ping.send);write64(diagnostic+8,app.ping.receive);
            write64(diagnostic+16,app.ping.matched_send);write64(diagnostic+24,app.ping.matched_receive);
            write64(diagnostic+32,app.ping.samples);write64(diagnostic+40,app.ping.unmatched_receive);
#endif
            ReleaseSRWLockExclusive(&app.ping.lock);
            if(!transfer(app.data,frame,(DWORD)bytes,1,WRITE_TIMEOUT_MS))return 0;
#ifdef PING_FLIGHT_DIAGNOSTIC
            if(!send_frame(MSG_DIAGNOSTIC,app.seq,diagnostic,sizeof(diagnostic)))return 0;
#endif
            continue;
        }
        send_error(1);return 0;
    }
}
/* No ETW operation may start until the parent has persisted this helper's
   identity and sends START. EOF/timeout before START leaves no session. */
static int await_start(void) {
    uint8_t bytes[FRAME_HEADER];ProtocolHeader h;
    if(!transfer(app.command,bytes,sizeof(bytes),0,PARENT_TIMEOUT_MS))return 0;
    if(!parse_header(bytes,sizeof(bytes),&h)||h.length||h.seq){send_error(1);return 0;}
    if(h.type==MSG_STOP)return 2;
    if(h.type!=MSG_START){send_error(1);return 0;}
    return 1;
}
void WinMainCRTStartup(void) {
    DWORD pid,init_result,wait,old_pid; uint64_t created,old_created; WCHAR base[64],old_nonce[33]; int ok=0,clean=1,started=0;
    HANDLE init_thread,wait_handles[2];
    Recovery recovery;
#ifdef PING_FLIGHT_DIAGNOSTIC
    if(flight_build_marker[0]!='T')ExitProcess(9);
#endif
    app.consumer=INVALID_PROCESSTRACE_HANDLE;InitializeSRWLock(&app.ping.lock);
    if(!parse_args(&pid,&created,base,old_nonce,&old_pid,&old_created)||!verify_parent(pid,created))goto done;
    /* The fresh nonce avoids PID reuse; the SID hash binds the name to the
       verified user. Neither value is an authentication secret. */
    if(!identity_for_nonce(base+10,app.session_name,&app.session_guid))goto done;
    app.data=open_pipe(base,0,pid);if(!app.data)goto done;
    app.command=open_pipe(base,1,pid);if(!app.command)goto done;
    if(!send_frame(MSG_HELLO,0,NULL,0))goto done;
    if(old_nonce[0]) {
        ZeroMemory(&recovery,sizeof(recovery));copy_w(recovery.nonce,old_nonce);recovery.pid=old_pid;recovery.created=old_created;
        init_thread=CreateThread(NULL,0,recover_proc,&recovery,0,NULL);
        if(!init_thread){send_error(5);goto done;}
        wait_handles[0]=init_thread;wait_handles[1]=app.parent;
        wait=WaitForMultipleObjects(2,wait_handles,FALSE,TRACE_RECOVER_TIMEOUT_MS);
        if(wait!=WAIT_OBJECT_0){send_error(5);CloseHandle(init_thread);ExitProcess(4);}
        CloseHandle(init_thread);if(!recovery.ok){send_error(5);goto done;}
        if(!send_frame(MSG_RECOVERED,0,NULL,0))goto done;
    }
    init_result=await_start();if(!init_result)goto done;if(init_result==2){ok=1;goto done;}
    started=1;
    if(!start_owned_trace())goto done;
    ok=run_protocol();
done:
    clean=started?stop_owned_trace():stop_trace();
    if(app.data) {
        if(clean)send_frame(MSG_CLEANED,0,NULL,0);else send_error(3);
    }
    if(app.command)CloseHandle(app.command);if(app.data)CloseHandle(app.data);if(app.parent)CloseHandle(app.parent);
    /* A timed-out owned ETW session may remain. The parent must report and
       clean only EldenTracker-PingNative-<pipe nonce> if necessary. */
    ExitProcess(clean?(ok?0:1):2);
}
