#ifndef NATIVE_ETW_PING_INGEST_H
#define NATIVE_ETW_PING_INGEST_H
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <evntrace.h>
#include <evntcons.h>
#include "native_ping_core.h"
#include "native_udp_decoder.h"
/* Consumer uses OpenTrace in converted timestamp mode; never RAW_TIMESTAMP.
   No logging, allocation, session control or I/O on the ETW event thread. */
typedef struct { SRWLOCK lock; PingState state; } NativePingContext;
static const GUID udp_provider={0xbf3a50c5,0xa9c9,0x4988,{0xa0,0x05,0x2d,0xf0,0xb7,0xc8,0x0f,0x80}};
static VOID WINAPI native_ping_ingest(PEVENT_RECORD event) {
    NativePingContext *ctx; int send; unsigned size; uint64_t endpoint; double when;
    if(!event || !IsEqualGUID(&event->EventHeader.ProviderId,&udp_provider))return;
    ctx=(NativePingContext*)event->UserContext; if(!ctx)return;
    if(!udp_decode_v1_v2(event->EventHeader.EventDescriptor.Version,event->EventHeader.EventDescriptor.Opcode,
                         (const unsigned char*)event->UserData,event->UserDataLength,&send,&size,&endpoint))return;
    when=(double)event->EventHeader.TimeStamp.QuadPart/10000.0;
    AcquireSRWLockExclusive(&ctx->lock);
    ping_event(&ctx->state,endpoint,send,size,when);
    ReleaseSRWLockExclusive(&ctx->lock);
}
#endif