#ifndef TRACKER_NATIVE_PING_PROTOCOL_H
#define TRACKER_NATIVE_PING_PROTOCOL_H

#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "native_ping_core.h"

/* Fixed-size protocol; no process names, paths, Steam IDs, or text commands. */
#define PROTOCOL_VERSION 1u
#define FRAME_HEADER 20u
#define FRAME_LIMIT 472u
#define MSG_TABLE 1u
#define MSG_QUERY 2u
#define MSG_STOP 3u
#define MSG_START 4u
#define MSG_PAUSE 5u
#define MSG_RESUME 6u
#define MSG_READY 16u
#define MSG_SNAPSHOT 17u
#define MSG_ERROR 18u
#define MSG_RECOVERED 19u
#define MSG_HELLO 20u
#define MSG_CLEANED 21u
#define MSG_DIAGNOSTIC 22u

typedef struct { uint8_t token[16]; uint32_t ipv4; uint16_t port; } ProtocolPeer;
typedef struct { uint16_t count; ProtocolPeer peers[TRACKED_MAX]; } ProtocolTable;
typedef struct { uint16_t type; uint32_t length; uint64_t seq; } ProtocolHeader;

/* A change of game can only switch tracing on an empty, current table. */
static int valid_trace_switch(const ProtocolHeader *h,uint64_t seq,uint16_t count,int paused) {
    return seq && h->seq==seq && !count && !h->length &&
           h->type==(paused ? MSG_RESUME : MSG_PAUSE);
}

static uint16_t read16(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }
static uint32_t read32(const uint8_t *p) { return (uint32_t)read16(p) | ((uint32_t)read16(p+2) << 16); }
static uint64_t read64(const uint8_t *p) { return (uint64_t)read32(p) | ((uint64_t)read32(p+4) << 32); }
static void write16(uint8_t *p, uint16_t v) { p[0]=(uint8_t)v; p[1]=(uint8_t)(v >> 8); }
static void write32(uint8_t *p, uint32_t v) { write16(p,(uint16_t)v); write16(p+2,(uint16_t)(v >> 16)); }
static void write64(uint8_t *p, uint64_t v) { write32(p,(uint32_t)v); write32(p+4,(uint32_t)(v >> 32)); }

static int parse_header(const uint8_t *data, size_t length, ProtocolHeader *h) {
    if (!data || !h || length != FRAME_HEADER || memcmp(data,"EPG1",4) || read16(data+4)!=PROTOCOL_VERSION) return 0;
    h->type=read16(data+6); h->length=read32(data+8); h->seq=read64(data+12);
    return h->length <= FRAME_LIMIT-FRAME_HEADER;
}
static void write_header(uint8_t *data, uint16_t type, uint32_t payload_len, uint64_t seq) {
    memcpy(data,"EPG1",4); write16(data+4,PROTOCOL_VERSION); write16(data+6,type);
    write32(data+8,payload_len); write64(data+12,seq);
}
/* The IPv4 integer is network notation, e.g. 1.2.3.4 == 0x01020304. */
static uint64_t protocol_endpoint(uint32_t ip, uint16_t port) {
    uint32_t reverse=((ip & 0x000000ffu)<<24)|((ip & 0x0000ff00u)<<8)|
                     ((ip & 0x00ff0000u)>>8)|((ip & 0xff000000u)>>24);
    return ((uint64_t)port<<32)|reverse;
}
static int parse_table(const uint8_t *data, size_t length, ProtocolTable *out) {
    ProtocolTable next; uint16_t count; size_t i,j; const uint8_t *p; uint8_t any;
    if (!data || !out || length < 4 || read16(data+2)!=0) return 0;
    count=read16(data); if (count>TRACKED_MAX || length!=4u+(size_t)count*24u) return 0;
    memset(&next,0,sizeof(next)); next.count=count;
    for (i=0;i<count;i++) {
        p=data+4+i*24; any=0; for(j=0;j<16;j++) any|=p[j];
        if (!any || !read32(p+16) || !read16(p+20) || read16(p+22)) return 0;
        memcpy(next.peers[i].token,p,16); next.peers[i].ipv4=read32(p+16); next.peers[i].port=read16(p+20);
        for (j=0;j<i;j++) if (!memcmp(next.peers[i].token,next.peers[j].token,16) ||
            (next.peers[i].ipv4==next.peers[j].ipv4 && next.peers[i].port==next.peers[j].port)) return 0;
    }
    *out=next; return 1;
}
static int table_tokens_consistent(const ProtocolTable *old, const ProtocolTable *next) {
    size_t i,j; for(i=0;i<next->count;i++) for(j=0;j<old->count;j++)
        if(!memcmp(next->peers[i].token,old->peers[j].token,16) &&
           (next->peers[i].ipv4!=old->peers[j].ipv4 || next->peers[i].port!=old->peers[j].port)) return 0;
    return 1;
}
/* Caller holds the ping-state lock. Preserve samples only for the same token
   and endpoint; a reconnect must get a new token and starts a fresh window. */
static void apply_table(PingState *state, const ProtocolTable *old, const ProtocolTable *next) {
    PingState replacement; size_t i,j; PingPeer *existing;
    memset(&replacement,0,sizeof(replacement));
    for(i=0;i<next->count;i++) {
        uint64_t endpoint=protocol_endpoint(next->peers[i].ipv4,next->peers[i].port);
        existing=0;
        for(j=0;j<old->count;j++) if(!memcmp(next->peers[i].token,old->peers[j].token,16) &&
            next->peers[i].ipv4==old->peers[j].ipv4 && next->peers[i].port==old->peers[j].port) {
            existing=ping_find(state,endpoint); break;
        }
        if(existing) replacement.peers[i]=*existing;
        else { replacement.peers[i].used=1; replacement.peers[i].endpoint=endpoint;
            replacement.peers[i].first_send=replacement.peers[i].outstanding=
            replacement.peers[i].last_receive=replacement.peers[i].ping=-1; }
    }
    *state=replacement;
}
static uint64_t round_even(double value) {
    uint64_t whole=(uint64_t)value; double part=value-(double)whole;
    if(part>0.5 || (part==0.5 && (whole&1))) ++whole;
    return whole;
}
/* Caller holds the ping-state lock and provides FRAME_LIMIT bytes. */
static size_t write_snapshot(uint8_t *frame, uint64_t seq, const ProtocolTable *table, PingState *state) {
    size_t i; uint8_t *row; PingPeer *p; uint16_t ping; uint32_t average,jitter; double n;
    size_t payload=4u+(size_t)table->count*28u;
    write_header(frame,MSG_SNAPSHOT,(uint32_t)payload,seq); write16(frame+20,table->count); write16(frame+22,0);
    for(i=0;i<table->count;i++) {
        row=frame+24+i*28; memcpy(row,table->peers[i].token,16);
        p=ping_find(state,protocol_endpoint(table->peers[i].ipv4,table->peers[i].port));
        ping=0xffffu; average=jitter=0xffffffffu;
        if(p && p->ping>=0 && p->ping<60000) {
            uint64_t rounded=round_even(p->ping);
            if(rounded<60000)ping=(uint16_t)rounded;
        }
        if(p && p->count>=PING_WINDOW) {
            n=p->average*10; if(n>=0 && n<599999.5) average=(uint32_t)round_even(n);
            n=p->jitter*10; if(n>=0 && n<599999.5) jitter=(uint32_t)round_even(n);
        }
        /* The formerly reserved word marks a rolling ETW sample number.
           Zero still means no sample number (including legacy collectors). */
        uint16_t sample=0;
        if(p && p->count && ping!=0xffffu)
            sample=(uint16_t)(0x8000u | (1u+(p->count-1u)%0x7fffu));
        write16(row+16,ping); write16(row+18,sample); write32(row+20,average); write32(row+24,jitter);
    }
    return FRAME_HEADER+payload;
}
#endif
