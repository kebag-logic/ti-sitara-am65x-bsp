// SPDX-License-Identifier: Apache-2.0
// Run the actual CRF receive state machine with either a datagram socket
// (substituted only for AF_PACKET setup) or the listener SPSC handoff.
#define rxsock_open fixture_open
#define setsockopt fixture_setsockopt
#include "../src/crf_rx.c"
#undef rxsock_open
#undef setsockopt
#include <assert.h>
#include <stdio.h>

// AF_PACKET filter/membership setup has no meaning on this AF_UNIX socket.
// Keep it in the substituted setup boundary; the real-veth bind-setup test
// covers its ordering and kernel packet filtering.
int fixture_setsockopt(int fd, int level, int name, const void *value, socklen_t len)
{
    (void)fd; (void)level; (void)name; (void)value; (void)len;
    return 0;
}
static int pair[2];
int fixture_open(struct rxsock_state *st, const char *name,
                 int (*filter)(int, uint64_t), int *index)
{
    (void)name; (void)filter;
    *index = 0;
    atomic_store(&st->result, 1);
    return pair[1];
}
static struct crf_rx_others box;
static const uint8_t dst[6] = {0x91,0xe0,0xf0,0,0xfe,1};
static const uint8_t src[6] = {2,0,0,0,0,1};
static struct milan_media_crf exercise(bool shared)
{
    memset(&box, 0, sizeof box);
    assert(socketpair(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK, 0, pair) == 0);
    struct gptp_time clk;
    gptp_time_init(&clk);
    struct milan_dp dp = {0};
    dp.n_sinks = 5;
    dp.sinks[4] = (struct milan_dp_sink){.stream_id=1,.dest_mac=0x91e0f000fe01ULL,
        .vlan_id=2,.listening=1,.bound=1,.binds=1,.format=CRF_MILAN_FORMAT,.started=1};
    struct media_ref ref = {0};
    struct crf_rx x;
    struct crf_rx_cfg cfg = {.ifname="fixture",.sink=4,.early_ns=1000000000,
        .interrupt_ns=1000000000,.cpu=-1,.clk=&clk,.dp=&dp,.ref=&ref,.others=&box};
    uint64_t diag_before=media_diag_read(4,MEDIA_RX_SEQ_GAP).count;
    int64_t mono_before=milan_mono_ns();
    assert(crf_rx_start(&x,&cfg)==0);
    for (unsigned i=0; !atomic_load(&box.stream_id) && i<1000; i++) usleep(1000);
    assert(atomic_load(&box.stream_id)==1);
    int64_t base=gptp_now(&clk)+2000000;
    for (unsigned i=0;i<80;i++) {
        struct crf_pdu p={.sv=true,.stream_id=1,.seq=(uint8_t)i,
            .type=CRF_TYPE_AUDIO_SAMPLE,.base_frequency=48000,
            .timestamp_interval=96,.n_timestamps=1,.vlan_tci=0x6002};
        p.timestamps[0]=base+2000000LL*i;
        // Bad format, mr, tu and sequence-gap accounting must remain identical.
        if(i==40)p.sv=false;
        if(i>=50)p.mr=true;
        if(i==60)p.tu=true;
        if(i==70)p.seq++;
        uint8_t frame[2048];
        size_t n=crf_build(frame,sizeof frame,dst,src,&p);
        assert(n);
        if(shared) crf_rx_post_frame(&box,frame,n,base-2000000+2000000LL*i);
        else assert(send(pair[0],frame,n,0)==(ssize_t)n);
        usleep(2000);
    }
    usleep(120000);
    struct milan_media_crf r={0};
    crf_rx_report(&x,&r);
    assert(r.pdus==80 && r.unsupported_format==1 && r.media_restarts==1);
    assert(r.timestamp_uncertain==1 && r.seq_mismatch==2);
    struct media_diag_value diag=media_diag_read(4,MEDIA_RX_SEQ_GAP);
    assert(diag.count==diag_before+2 && diag.last_ns>=(uint64_t)mono_before);
    assert(r.media_locked>=1 && ref.run>0);
    assert(atomic_load(&box.dropped)==0);
    crf_rx_stop(&x);
    close(pair[0]);
    assert(box.wake==0);
    return r;
}
int main(void)
{
	media_diagnostics = true;
    struct milan_media_crf socket=exercise(false), shared=exercise(true);
    assert(socket.pdus==shared.pdus && socket.seq_mismatch==shared.seq_mismatch);
    assert(socket.unsupported_format==shared.unsupported_format);
    assert(socket.timestamp_uncertain==shared.timestamp_uncertain);
    assert(socket.media_restarts==shared.media_restarts);
    memset(&box,0,sizeof box);
    atomic_store(&box.stream_id,1);
    atomic_store(&box.dest_mac,0x91e0f000fe01ULL);
    struct crf_pdu p={.sv=true,.stream_id=1,.seq=7,.type=1,.base_frequency=48000,
        .timestamp_interval=96,.n_timestamps=1,.vlan_tci=0x6002};
    uint8_t f[2048]; size_t n=crf_build(f,sizeof f,dst,src,&p);
    crf_rx_post_frame(&box,f,n,1234);
    memset(f,0,sizeof f); // UMEM may be reused immediately.
    assert(box.e[0].at==1234 && box.e[0].seq==7 && box.e[0].len==n);
    assert(crf_parse(box.e[0].frame,n,&p) && p.seq==7);
    n=crf_build(f,sizeof f,dst,src,&p);
    for(unsigned i=1;i<CRF_RX_OTHERS;i++)crf_rx_post_frame(&box,f,n,1234);
    crf_rx_post_frame(&box,f,n,1234);
    assert(atomic_load(&box.head)==CRF_RX_OTHERS && atomic_load(&box.dropped)==1);
    atomic_store(&box.tail,CRF_RX_OTHERS);
    atomic_store(&box.generation,9);
    crf_rx_post_frame(&box,f,n,1235);
    assert(box.e[0].generation==9 && box.e[0].at==1235);
    puts("PASS CRF handoff: actual socket/shared state machines; 80 PDUs, counters, clock lock, wakeup, UMEM lifetime, bounded overflow, wrap/generation");
    return 0;
}
