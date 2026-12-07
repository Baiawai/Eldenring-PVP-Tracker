#ifndef NATIVE_UDP_DECODER_H
#define NATIVE_UDP_DECODER_H
#include <stdint.h>
#include <stddef.h>
/* Version 1/2 only, 20 byte minimum. Explicit offsets and memcpy-like byte
   decoding avoid unaligned access. Little-endian address matches TraceEvent's
   IPAddress(GetInt32At()). Network-order port is converted to host order. */
static uint32_t udp_le32(const unsigned char *p){return (uint32_t)p[0]|((uint32_t)p[1]<<8)|((uint32_t)p[2]<<16)|((uint32_t)p[3]<<24);}
static int udp_decode_v1_v2(unsigned version,unsigned opcode,const unsigned char *data,size_t length,
                             int *send,unsigned *size,uint64_t *endpoint){
    const unsigned char *ip,*port; uint16_t host_port;
    if(!data || !send || !size || !endpoint || (version!=1 && version!=2) || length<20 || (opcode!=10 && opcode!=11))return 0;
    *send=opcode==10; *size=udp_le32(data+4);
    if((*send && *size!=56)||(!*send && *size!=68))return 0;
    ip=data+(*send?8:12); port=data+(*send?16:18);
    host_port=(uint16_t)(((uint16_t)port[0]<<8)|port[1]);
    *endpoint=((uint64_t)host_port<<32)|udp_le32(ip); return 1;
}
#endif