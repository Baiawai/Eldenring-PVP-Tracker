#ifndef NATIVE_PING_CORE_H
#define NATIVE_PING_CORE_H
#include <stdint.h>
#include <string.h>
#define TRACKED_MAX 16
#define PING_WINDOW 10

typedef struct {
    int used;
    uint64_t endpoint;
    double first_send, outstanding, last_receive, ping;
    double samples[PING_WINDOW], average, jitter;
    uint64_t count, sent, late;
} PingPeer;
typedef struct { PingPeer peers[TRACKED_MAX]; } PingState;
static PingPeer *ping_find(PingState *s, uint64_t endpoint) {
    int i; for (i=0;i<TRACKED_MAX;i++) if (s->peers[i].used && s->peers[i].endpoint == endpoint) return &s->peers[i];
    return 0;
}
static int ping_register(PingState *s, uint64_t endpoint) {
    int i; PingPeer *p=ping_find(s,endpoint);
    if (!p) for (i=0;i<TRACKED_MAX;i++) if (!s->peers[i].used) { p=&s->peers[i]; break; }
    if (!p) return 0;
    memset(p,0,sizeof(*p)); p->used=1; p->endpoint=endpoint;
    p->first_send=p->outstanding=p->last_receive=p->ping=-1;
    return 1;
}
static void ping_unregister(PingState *s,uint64_t endpoint) {
    PingPeer *p=ping_find(s,endpoint); if (p) memset(p,0,sizeof(*p));
}
static double ping_sqrt(double v) {
    double x; int i;
    if (v<=0) return 0;
    x=v>=1?v:1;
    for (i=0;i<64;i++) x=(x+v/x)/2;
    return x;
}
static void ping_event(PingState *s,uint64_t endpoint,int send,unsigned size,double when) {
    PingPeer *p; int i; double delta,variance;
    if ((send && size!=56) || (!send && size!=68)) return;
    p=ping_find(s,endpoint); if (!p) return;
    if (send) {
        /* ETW buffers may be delivered out of timestamp order. Do not let an
           older send replace a more recent outstanding observation. */
        if ((p->first_send!=-1 && when<p->first_send) || (p->outstanding!=-1 && when<p->outstanding)) return;
        if (p->first_send==-1) p->first_send=when;
        ++p->sent;
        if (p->outstanding==-1 || when-p->first_send<10000) p->outstanding=when;
        else ++p->late;
        return;
    }
    if (p->outstanding==-1) return;
    delta=when-p->outstanding;
    if (!(delta>=0)) return; /* older receive: retain the outstanding send */
    if (delta>=60000) { p->outstanding=-1; return; } /* stale, not a ping */
    p->last_receive=when; p->ping=when-p->outstanding;
    p->samples[p->count++ % PING_WINDOW]=p->ping;
    if (p->count>=PING_WINDOW) {
        p->average=0; for (i=0;i<PING_WINDOW;i++) p->average+=p->samples[i];
        p->average/=PING_WINDOW; variance=0;
        for (i=0;i<PING_WINDOW;i++) { delta=p->samples[i]-p->average; variance+=delta*delta; }
        p->jitter=ping_sqrt(variance/PING_WINDOW);
    }
    p->outstanding=-1;
}
#endif
