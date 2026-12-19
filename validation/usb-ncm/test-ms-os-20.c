/* SPDX-License-Identifier: MIT */
/* Compile the actual kernel serializer with host stubs; no USB/device access. */
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stddef.h>
typedef uint8_t u8;
#define USB_COMP_EP0_OS_DESC_BUFSIZ 4096
#define USB_DT_DEVICE_CAPABILITY 16
#define USB_PLAT_DEV_CAP_TYPE 5
#define USB_DIR_IN 0x80
#define USB_TYPE_VENDOR 0x40
#define USB_RECIP_DEVICE 0
#define le16_to_cpu(x) (x)
#define min_t(t, a, b) ((t)(a) < (t)(b) ? (t)(a) : (t)(b))
static void put_unaligned_le16(unsigned x, u8 *p) { p[0]=x; p[1]=x>>8; }
static void put_unaligned_le32(unsigned x, u8 *p) {
    put_unaligned_le16(x,p); put_unaligned_le16(x>>16,p+2);
}
struct usb_os_desc { int ext_prop_count; char *ext_compat_id; };
struct usb_os_desc_table { int if_id; struct usb_os_desc *os_desc; };
struct usb_function {
    struct usb_function *next;
    int os_desc_n;
    struct usb_os_desc_table *os_desc_table;
};
struct usb_configuration {
    struct usb_function *functions;
    u8 bConfigurationValue, next_interface_id;
};
#define list_for_each_entry(f, head, member) for (f = *(head); f; f = f->next)
struct usb_request { u8 *buf; };
struct usb_composite_dev {
    int use_os_string;
    u8 b_vendor_code;
    struct usb_configuration *os_desc_config;
    struct usb_request *os_desc_req;
};
struct usb_ctrlrequest { u8 bRequestType, bRequest; uint16_t wValue,wIndex,wLength; };
#include "u_ms_os_20.h"
static void hex(const u8 *p, int n) { for (int i=0;i<n;i++) printf("%02x",p[i]); }
int main(void) {
    u8 buf[4097], cap[29];
    char id[16] = "WINNCM";
    struct usb_os_desc d = {0, id};
    struct usb_os_desc_table t = {3, &d};
    struct usb_function ncm = {NULL, 1, &t}, audio = {&ncm, 0, NULL};
    struct usb_configuration c = {&audio, 1, 5};
    struct usb_request req = {buf};
    struct usb_composite_dev dev = {1, 0xbc, &c, &req};
    struct usb_ctrlrequest ctrl = {0xc0, 0xbc, 0, 7, 46};
    memset(buf, 0xa5, sizeof(buf)); memset(cap, 0xa5, sizeof(cap));
    assert(ms_os_20_desc(&dev,NULL)==46);
    assert(ms_os_20_cap(&dev,cap)==28 && cap[28]==0xa5);
    assert(ms_os_20_request(&dev,&ctrl)==46 && buf[46]==0xa5);
    /* Table 11 names the configuration by index: c.1 is index 0. */
    assert(buf[14]==0 && buf[22]==3 && !memcmp(buf+30,"WINNCM\0\0",8));
    printf("{\"bos_hex\":\"050f210001"); hex(cap,28);
    printf("\",\"ms_os_20_hex\":\""); hex(buf,46);
    printf("\",\"setup_hex\":\"c0bc000007002e00\"}\n");
    const unsigned lengths[] = {0,1,9,10,45,46,47,65535};
    for (unsigned i=0;i<sizeof(lengths)/sizeof(lengths[0]);i++) {
        ctrl.wLength=lengths[i];
        assert(ms_os_20_request(&dev,&ctrl)==(int)(lengths[i]<46?lengths[i]:46));
    }
    const u8 types[] = {0x40,0xc1,0xc2,0x80,0xe0};
    for (unsigned i=0;i<sizeof(types);i++) {
        ctrl.bRequestType=types[i]; assert(ms_os_20_request(&dev,&ctrl)==-EOPNOTSUPP);
    }
    ctrl.bRequestType=0xc0;
    ctrl.wValue=1; assert(ms_os_20_request(&dev,&ctrl)==-EOPNOTSUPP); ctrl.wValue=0;
    ctrl.wIndex=8; assert(ms_os_20_request(&dev,&ctrl)==-EOPNOTSUPP); ctrl.wIndex=7;
    ctrl.bRequest=0xbd; assert(ms_os_20_request(&dev,&ctrl)==-EOPNOTSUPP); ctrl.bRequest=0xbc;
    d.ext_prop_count=1; assert(ms_os_20_desc(&dev,NULL)==-EOPNOTSUPP); d.ext_prop_count=0;
    t.if_id=-1; assert(ms_os_20_desc(&dev,NULL)==-EINVAL);
    t.if_id=5; assert(ms_os_20_desc(&dev,NULL)==-EINVAL); t.if_id=3;
    /* Interface IDs come from bind, never hardcoded to zero or three. */
    t.if_id=2; assert(ms_os_20_desc(&dev,buf)==46 && buf[22]==2); t.if_id=3;
    id[0]=0; assert(ms_os_20_desc(&dev,NULL)==-EINVAL); id[0]='W';
    dev.use_os_string=0; assert(ms_os_20_desc(&dev,NULL)==-EINVAL); dev.use_os_string=1;
    dev.b_vendor_code=0; assert(ms_os_20_desc(&dev,NULL)==-EINVAL); dev.b_vendor_code=0xbc;
    dev.os_desc_config=NULL; assert(ms_os_20_desc(&dev,NULL)==-EINVAL); dev.os_desc_config=&c;
    struct usb_os_desc_table many[150];
    for (unsigned i=0;i<150;i++) many[i]=t;
    ncm.os_desc_table=many; ncm.os_desc_n=150;
    assert(ms_os_20_desc(&dev,buf)==-EOVERFLOW && buf[4096]==0xa5);
    /* RNDIS linked first, at interface 0, with its sub-ID, then audio. */
    char rndis_id[16] = "RNDIS\0\0\0" "5162001";
    struct usb_os_desc rd = {0, rndis_id};
    struct usb_os_desc_table rt = {0, &rd};
    struct usb_function audio_after = {NULL, 0, NULL}, rndis = {&audio_after, 1, &rt};
    struct usb_configuration rc = {&rndis, 1, 5};
    dev.os_desc_config=&rc;
    assert(ms_os_20_desc(&dev,buf)==46 && buf[14]==0 && buf[22]==0);
    assert(!memcmp(buf+30,"RNDIS\0\0\0" "5162001\0",16));
    fprintf(stderr,"PASS: kernel serializer, scope, lengths, request rejection, bounds, RNDIS at index 0\n");
}
