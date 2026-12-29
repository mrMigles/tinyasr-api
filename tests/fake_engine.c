/* Test double for the version 10 C ABI. No real speech recognition. */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
uint32_t tinyasr_version(void) {return 10;}
void *tinyasr_load_file(const char*a,const char*b,char*e,size_t n){return malloc(1);}
void tinyasr_set_threads(void*m,uint32_t n){}
uint32_t tinyasr_lang_count(void*m){return 3;}
const char *tinyasr_lang(void*m,uint32_t n){const char *l[]={"en","ru","uk"};return l[n];}
void tinyasr_free(void*m){free(m);}
void *tinyasr_file_new(void*m,const char*l,uint32_t beam,char*e,size_t n){return calloc(1,1);}
void tinyasr_file_set_context(void*f,const char*t,const char*d,const char*c,float s){}
void tinyasr_file_push(void*f,const float*p,size_t n){}
void tinyasr_file_finish(void*f){*(char*)f=1;}
const char *tinyasr_file_next(void*f){if(*(char*)f==1){*(char*)f=2;return "[{\"text\":\"test\",\"start\":0.0,\"end\":0.1}]";}return NULL;}
void tinyasr_file_free(void*f){free(f);}
void *tinylid_load(const uint8_t*m,size_t n){return malloc(1);}
int32_t tinylid_set_vad(void*m,const uint8_t*v,size_t n){return 0;}
void tinylid_set_threads(void*m,uint32_t n){}
int32_t tinylid_detect(void*m,const float*a,size_t n,const char*c,char*l,size_t len,float*p){strcpy(l,"en");*p=1.0;return 1;}
void tinylid_free(void*m){free(m);}
