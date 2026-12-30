#include "../../application/steam_peers/native_ping/native_etw_ping_ingest.h"
#include "../../application/steam_peers/native_ping/protocol.h"
#include "../../application/steam_peers/native_ping/recovery_validation.h"
#include <stdio.h>

#define CHECK(condition) do { if(!(condition)) { fprintf(stderr,"line %d\n",__LINE__);return 1; } } while(0)
static void table_row(uint8_t *row, unsigned token, uint32_t ip, uint16_t port) {
    memset(row,0,24);row[0]=(uint8_t)token;write32(row+16,ip);write16(row+20,port);
}
int main(void) {
    uint8_t input[FRAME_LIMIT]={0}, output[FRAME_LIMIT]={0}, data[20]={0};
    ProtocolHeader h; ProtocolTable first={0}, next={0}, before={0};
    NativePingContext ctx={0}; EVENT_RECORD event={0}; PingPeer *peer; uint64_t endpoint; int i;
    TraceProperties trace={0};GUID expected={0x12345678,0,0,{0}};
    InitializeSRWLock(&ctx.lock);
    write_header(input,MSG_PAUSE,0,1);
    CHECK(parse_header(input,FRAME_HEADER,&h) && valid_trace_switch(&h,1,0,0));
    CHECK(!valid_trace_switch(&h,1,0,1) && !valid_trace_switch(&h,1,1,0) && !valid_trace_switch(&h,2,0,0));
    write_header(input,MSG_RESUME,0,1);
    CHECK(parse_header(input,FRAME_HEADER,&h) && valid_trace_switch(&h,1,0,1));
    CHECK(!valid_trace_switch(&h,1,0,0) && !valid_trace_switch(&h,1,1,1));
    h.length=1; CHECK(!valid_trace_switch(&h,1,0,1));
    h.length=0;h.seq=0;CHECK(!valid_trace_switch(&h,0,0,1));
    write_header(input,MSG_TABLE,28,1);
    CHECK(parse_header(input,FRAME_HEADER,&h) && h.type==MSG_TABLE && h.length==28 && h.seq==1);
    input[4]=2; CHECK(!parse_header(input,FRAME_HEADER,&h)); input[4]=1;
    write32(input+8,FRAME_LIMIT); CHECK(!parse_header(input,FRAME_HEADER,&h));
    write16(input,1);write16(input+2,0);table_row(input+4,1,0x01020304u,8080);
    CHECK(parse_table(input,28,&first) && first.count==1 && first.peers[0].port==8080);
    CHECK(protocol_endpoint(0x01020304u,8080)==(((uint64_t)8080<<32)|0x04030201u));
    before=first; CHECK(!parse_table(input,27,&first) && !memcmp(&first,&before,sizeof(first)));
    input[4]=0; CHECK(!parse_table(input,28,&first)); input[4]=1;
    write16(input+2,1);CHECK(!parse_table(input,28,&first));write16(input+2,0);
    write16(input,2);table_row(input+28,1,0x05060708u,80);CHECK(!parse_table(input,52,&next));
    table_row(input+28,2,0x01020304u,8080);CHECK(!parse_table(input,52,&next));
    table_row(input+28,2,0x05060708u,80);CHECK(parse_table(input,52,&next));
    CHECK(table_tokens_consistent(&first,&next)); next.peers[0].port=8081;CHECK(!table_tokens_consistent(&first,&next));
    write16(input,17); CHECK(!parse_table(input,4,&next));

    trace.props.Wnode.Guid=expected;trace.props.LogFileMode=EVENT_TRACE_SYSTEM_LOGGER_MODE|EVENT_TRACE_REAL_TIME_MODE|EVENT_TRACE_STOP_ON_HYBRID_SHUTDOWN;
    trace.props.EnableFlags=EVENT_TRACE_FLAG_NETWORK_TCPIP;
    CHECK(expected_session(&trace,&expected));
    trace.props.Wnode.Guid.Data1++;CHECK(!expected_session(&trace,&expected));trace.props.Wnode.Guid=expected;
    trace.props.LogFileMode|=EVENT_TRACE_FILE_MODE_CIRCULAR;CHECK(!expected_session(&trace,&expected));
    trace.props.LogFileMode=EVENT_TRACE_SYSTEM_LOGGER_MODE|EVENT_TRACE_REAL_TIME_MODE|EVENT_TRACE_STOP_ON_HYBRID_SHUTDOWN;
    trace.props.EnableFlags=0;CHECK(!expected_session(&trace,&expected));trace.props.EnableFlags=EVENT_TRACE_FLAG_NETWORK_TCPIP;
    trace.logfile[0]=L'x';CHECK(!expected_session(&trace,&expected));

    apply_table(&ctx.state,&(ProtocolTable){0},&first);
    endpoint=protocol_endpoint(first.peers[0].ipv4,first.peers[0].port);
    peer=ping_find(&ctx.state,endpoint);CHECK(peer && peer->ping==-1);
    CHECK(write_snapshot(output,1,&first,&ctx.state)==52 && read16(output+40)==0xffffu && read32(output+44)==0xffffffffu);
    event.EventHeader.ProviderId=udp_provider;event.EventHeader.EventDescriptor.Version=2;
    event.UserContext=&ctx;event.UserData=data;event.UserDataLength=sizeof(data);
    data[8]=1;data[9]=2;data[10]=3;data[11]=4;data[16]=0x1f;data[17]=0x90;
    data[12]=1;data[13]=2;data[14]=3;data[15]=4;data[18]=0x1f;data[19]=0x90;
    for(i=0;i<10;i++) {
        data[4]=56;event.EventHeader.EventDescriptor.Opcode=10;event.EventHeader.TimeStamp.QuadPart=1000000+(LONGLONG)i*10000000;
        native_ping_ingest(&event);
        data[4]=68;event.EventHeader.EventDescriptor.Opcode=11;event.EventHeader.TimeStamp.QuadPart+=300000;
        native_ping_ingest(&event);
    }
    CHECK(peer->count==10 && peer->ping==30 && peer->average==30 && peer->jitter==0);
#ifdef PING_FLIGHT_DIAGNOSTIC
    CHECK(ctx.send==10 && ctx.receive==10 && ctx.matched_send==10 && ctx.matched_receive==10 && ctx.samples==10);
    data[8]=9; data[4]=56;event.EventHeader.EventDescriptor.Opcode=10;native_ping_ingest(&event);
    CHECK(ctx.send==11 && ctx.matched_send==10);
    data[12]=9;data[4]=68;event.EventHeader.EventDescriptor.Opcode=11;native_ping_ingest(&event);
    CHECK(ctx.receive==11 && ctx.matched_receive==10 && ctx.unmatched_receive==1 && ctx.samples==10);
#endif
    ping_event(&ctx.state,endpoint,1,56,20000);
    ping_event(&ctx.state,endpoint,0,68,19999);CHECK(peer->count==10 && peer->outstanding==20000);
    ping_event(&ctx.state,endpoint,0,68,80000);CHECK(peer->count==10 && peer->outstanding==-1);
    ping_event(&ctx.state,endpoint,1,56,90000);
    ping_event(&ctx.state,endpoint,0,68,149999.9);CHECK(peer->count==11 && peer->ping<60000);
    peer->count=10;peer->ping=30;peer->average=30;peer->jitter=0;
    write_snapshot(output,3,&first,&ctx.state);
    CHECK(read16(output+40)==30 && read32(output+44)==300 && read32(output+48)==0);
    CHECK(read16(output+42)==0x800au);
    peer->ping=59999.5;write_snapshot(output,3,&first,&ctx.state);CHECK(read16(output+40)==0xffffu);
    CHECK(read16(output+42)==0);
    peer->ping=59999.4;write_snapshot(output,3,&first,&ctx.state);CHECK(read16(output+40)==59999u);
    peer->average=59999.99;peer->jitter=60000;write_snapshot(output,3,&first,&ctx.state);
    CHECK(read32(output+44)==0xffffffffu && read32(output+48)==0xffffffffu);
    event.EventHeader.EventDescriptor.Version=3;native_ping_ingest(&event);CHECK(peer->count==10);
    apply_table(&ctx.state,&first,&first);CHECK(ping_find(&ctx.state,endpoint)->count==10);
    next=first;next.peers[0].token[0]=3;apply_table(&ctx.state,&first,&next);
    CHECK(ping_find(&ctx.state,endpoint)->count==0 && ping_find(&ctx.state,endpoint)->ping==-1);
    puts("native ping synthetic protocol and event tests passed");return 0;
}
