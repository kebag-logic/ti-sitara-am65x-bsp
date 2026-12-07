// SPDX-License-Identifier: Apache-2.0
#include "media.h"
#include <assert.h>
#include <stdatomic.h>
#include <pthread.h>
#include <stdio.h>
static atomic_bool done;
static void *writer(void *arg)
{
 (void)arg;
 for(uint64_t i=0;i<1000000;i++) {
  struct media_trace_record r;
  for(unsigned j=0;j<MEDIA_TRACE_WORDS;j++) r.word[j]=i*17+j;
  media_trace_note(0,&r);
 }
 atomic_store(&done,true);return NULL;
}
int main(void)
{
 pthread_t t;assert(pthread_create(&t,NULL,writer,NULL)==0);
 uint64_t checked=0;
 do {
  uint64_t end=media_trace_head(0);
  if(!end)continue;
  struct media_trace_record r;
  if(media_trace_read(0,end-1,&r)) {
   for(unsigned j=0;j<MEDIA_TRACE_WORDS;j++)assert(r.word[j]==(end-1)*17+j);
   checked++;
  }
 }while(!atomic_load(&done));
 pthread_join(t,NULL);assert(checked>0);
 printf("concurrent trace snapshots: %llu coherent records PASS\n",(unsigned long long)checked);
 return 0;
}
