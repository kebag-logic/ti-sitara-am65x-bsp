// SPDX-License-Identifier: Apache-2.0
#define main mediad_main
#include "../src/milan_mediad.c"
#undef main
#include <assert.h>
int main(void)
{
 media_diagnostics = true;
 FILE *out=tmpfile(); assert(out);
 int saved=dup(STDERR_FILENO); assert(saved>=0);
 assert(dup2(fileno(out),STDERR_FILENO)>=0);
 struct milan_media m={.n_listeners=1}; struct gptp_time clk; gptp_time_init(&clk);
 m.listener[0].underruns=7;
 report(&m,&clk); fflush(stderr);
 assert(dup2(saved,STDERR_FILENO)>=0); close(saved);
 rewind(out); char log[16384]={0}; size_t n=fread(log,1,sizeof(log)-1,out); assert(n>0);
 fclose(out);
 assert(!strstr(log,"| lost "));
 assert(strstr(log,"write_rejected 7"));
 assert(strstr(log,"event=rx_late_drop"));
 puts("report names: rejected writes and rx_late_drop, no lost label PASS");
 return 0;
}
