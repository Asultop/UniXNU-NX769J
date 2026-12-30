"""24A446 IOSurface attachments using the actual selector and trap implementations."""
import os
import shlex
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

DISPLAY = Path(__file__).resolve().parents[1] / 'package/display'


def fixture():
    s = (DISPLAY/'SweetSurface.cpp').read_text()

    def between(start, end):
        first = s.index(start)
        return s[first:s.index(end, first)]

    h = r'''
#include <cassert>
#include <cstdint>
#include <cstddef>
#include <cstring>
#include <cstdio>
#include <thread>
#include <atomic>
#include <mutex>
#include <array>
#include <algorithm>
#include <vector>
using namespace std;
using IOReturn=int;
using IOLock=std::mutex;
using user_addr_t=uintptr_t;
enum {kIOReturnSuccess=0,kIOReturnBadArgument,kIOReturnNotFound,kIOReturnNoSpace,kIOReturnIOError,kIOReturnBusy,kIOReturnNoMemory};
enum {kIODirectionOut=1,kIODirectionIn=2};
#define kOSSerializeBinarySignature "\323\0\0"
constexpr uint32_t kOSSerializeDictionary=0x01000000U,kOSSerializeEndCollecton=0x80000000U;
#define NX769J_RESIDENT_IO 1
#define SWEET_SURFACE_TIMESTAMPS 0x800
#define IOLog printf
#define bzero(p, n) memset((p), 0, (n))
thread_local int held;
// The host fixture models libkern ownership and a subset of the binary
// property types. Wire validation and request handling use production code.
#include <map>
#include <string>
#include <cstdlib>
constexpr uint32_t kOSSerializeSet=0x03000000u,kOSSerializeArray=0x02000000u,
 kOSSerializeNumber=0x04000000u,kOSSerializeSymbol=0x08000000u,
 kOSSerializeString=0x09000000u,kOSSerializeData=0x0a000000u,
 kOSSerializeBoolean=0x0b000000u,kOSSerializeObject=0x0c000000u,
 kOSSerializeTypeMask=0x7f000000u,kOSSerializeDataMask=0xffffffu;
static atomic<int> liveObjects{0}, liveBuffers{0};
static bool failSerial,failDecode;
static int failAlloc;
static void *IOMallocData(size_t n) {
 assert(!held);
 if(failAlloc && !--failAlloc)return nullptr;
 void *p=malloc(n);assert(p);++liveBuffers;return p;
}
static void IOFreeData(void *p,size_t n){assert(!held && p && n);free(p);--liveBuffers;}
struct OSObject {
 unsigned users=1;
 OSObject(){++liveObjects;}
 virtual ~OSObject(){--liveObjects;}
 void retain(){++users;}
 void release(){assert(users && !held);if(!--users)delete this;}
};
struct OSString:OSObject {
 string s;
 explicit OSString(string x):s(x){}
 unsigned getLength()const{return unsigned(s.size());}
 bool isEqualTo(const char *other)const{return s==other;}
};
struct Number:OSObject {
 uint64_t v;
 explicit Number(uint64_t n):v(n){}
};
struct SweetSurfaceRef;
struct OSArray:OSObject {
 SweetSurfaceRef *one;
 vector<OSObject*> items;
 explicit OSArray(SweetSurfaceRef* x=nullptr):one(x){}
 ~OSArray(){for(auto *x:items)x->release();}
 void flushCollection(){one=nullptr;}
 unsigned getCount(){return one?1:unsigned(items.size());}
 OSObject *getObject(unsigned i){return one?reinterpret_cast<OSObject*>(one):items.at(i);}
};
struct OSSerialize:OSObject {
 vector<uint32_t> words;
 static OSSerialize *binaryWithCapacity(unsigned){return failSerial?nullptr:new OSSerialize;}
 char *text(){return reinterpret_cast<char*>(words.data());}
 unsigned getLength(){return unsigned(words.size()*4);}
};
static void emitString(vector<uint32_t>& out,const string& key,bool last){
 out.push_back((last?0x80000000u:0)|kOSSerializeString|unsigned(key.size()));
 size_t i=out.size();out.resize(i+(key.size()+3)/4,0);
 if(key.size())memcpy(&out[i],key.data(),key.size());
}
struct OSDictionary:OSObject {
 map<string,OSObject*> items;
 ~OSDictionary(){flushCollection();}
 static OSDictionary *withCapacity(unsigned){return new OSDictionary;}
 OSObject *getObject(const char *key){auto it=items.find(key);return it==items.end()?nullptr:it->second;}
 bool setObject(const char *key,OSObject *value){OSString k(key);return setObject(&k,value);}
 bool setObject(OSString *key,OSObject *value){
    auto *&prev=items[key->s];value->retain();if(prev)prev->release();prev=value;return true;
 }
 void removeObject(const char *s){
    auto it=items.find(s);if(it!=items.end()){it->second->release();items.erase(it);}
 }
 void removeObject(OSString *key){removeObject(key->s.c_str());}
 void flushCollection(){for(auto &p:items)p.second->release();items.clear();}
 unsigned getCount()const{return unsigned(items.size());}
 bool merge(OSDictionary *other){
    for(auto &p:other->items){OSString k(p.first);setObject(&k,p.second);}return true;
 }
 bool serialize(OSSerialize *s)const{
    s->words={0xd3,0x81000000u|getCount()};
    unsigned left=getCount();
    for(auto &p:items){
        emitString(s->words,p.first,false);
        auto *num=dynamic_cast<Number*>(p.second);
        if(!num)return false;
        s->words.push_back(0x04000040u|(--left?0:0x80000000u));
        s->words.push_back(uint32_t(num->v));s->words.push_back(uint32_t(num->v>>32));
    }
    return true;
 }
};
static OSObject *readItem(const uint32_t *&p) {
 uint32_t h=*p++,n=h&0xffffff;
 switch(h&0x7f000000){
 case kOSSerializeArray:{
    auto *list=new OSArray;
    while(n--)list->items.push_back(readItem(p));
    return list;
 }
 case kOSSerializeDictionary:{
    auto *dict=new OSDictionary;
    while(n--){
        auto *key=dynamic_cast<OSString*>(readItem(p));assert(key);
        auto *obj=readItem(p);dict->setObject(key,obj);key->release();obj->release();
    }
    return dict;
 }
 case kOSSerializeString:{
    auto *s=new OSString(string(reinterpret_cast<const char*>(p),n));p+=(n+3)/4;return s;
 }
 case kOSSerializeNumber:{
    uint64_t v;memcpy(&v,p,8);p+=2;return new Number(v);
 }
 default: assert(false);return nullptr;
 }
}
static OSObject *OSUnserializeBinary(const char *data,unsigned n,OSString**){
 assert(!held && n>=8 && !(n&3));
 if(failDecode)return nullptr;
 vector<uint32_t> words(n/4);memcpy(words.data(),data,n);
 assert(words[0]==0xd3);const uint32_t *p=words.data()+1;
 auto *v=readItem(p);assert(p==words.data()+words.size());return v;
}
#define OSDynamicCast(C,v) dynamic_cast<C*>(v)

#include "Nx769jSurfaceValues.h"
static mutex table;
static mutex* sweet_surface_lock=&table;
static thread_local IOLock *watched;
static thread_local unsigned acquisitions;
static void IOLockLock(IOLock *m) { assert(!held); m->lock(); if(m==watched)++acquisitions; if(m==sweet_surface_lock)++held; }
static void IOLockUnlock(IOLock *m) { if(m==sweet_surface_lock){assert(held==1);--held;}m->unlock(); }
static int copyout(const void *p,user_addr_t out,size_t n) { assert(!held); if(out==1) return -1; memcpy((void*)out,p,n);return 0; }
struct Buf {
 alignas(8) array<uint8_t,16384> v{};
 void *getBytesNoCopy(){return v.data();}
 size_t length=4096;
 bool shortRead=false,shortWrite=false,stallWrite=false,stallRead=false;
 int prepared=0,completed=0,direction=0,prepError=0,completeError=0;
 int prepare(int d){
   assert(!held && !direction);
   if(prepError)return prepError;
   ++prepared;direction=d;return 0;
 }
 int complete(int d){
   assert(!held && direction==d);
   ++completed;direction=0;return completeError;
 }
 atomic<bool> inside{false}, resume{false};
 void waitForTest(){inside=true;while(!resume.load())this_thread::yield();}
 size_t readBytes(size_t o,void*p,size_t n){assert(!held && n+o<=v.size() && direction==kIODirectionOut);if(stallRead)waitForTest();memcpy(p,&v[o],n);return n-shortRead;}
 size_t getLength(){return length;}
 size_t writeBytes(size_t o,const void*p,size_t n){assert(!held && n+o<=v.size() && direction==kIODirectionIn);if(stallWrite)waitForTest();memcpy(&v[o],p,n);return n-shortWrite;}
};
using IOMemoryDescriptor=Buf;
struct SweetSurface {
 nx_values::Blob *values=nullptr; IOLock mutex; IOLock *valueLock=&mutex;
 uint32_t id=11; Buf store; Buf *state=&store; atomic<int> refs{1};
 void retain(){assert(refs.fetch_add(1)>0);}
 void release(){assert(!held);assert(refs.fetch_sub(1)>1);}
};
struct SweetSurfaceRef { SweetSurface *surface; };
struct IOExternalMethodArguments {
 const void *structureInput=nullptr;
 uint32_t structureInputSize=0;
 uint32_t scalarInputCount=0;
 uint64_t scalarInput[2]={};
 Buf* structureInputDescriptor=nullptr;
 Buf* structureOutputDescriptor=nullptr;
 uint32_t structureOutputDescriptorSize=0;
 void *structureOutput=nullptr;
 uint32_t structureOutputSize=0;
};
struct IOSurfaceRootUserClient {
 IOLock *fLock; OSArray *fRefs;
 nx_values::Blob *fBridged=nullptr; bool fValuesClosed=false;
 struct EventClient { bool closed=false; void close(){closed=true;} } fEvents{};
 IOReturn route(unsigned, IOExternalMethodArguments *);
 IOReturn clientClose();
 void terminate() {}
 IOReturn trapClearBulk(void*,void*,void*,void*,void*,void*);
 IOReturn trapClearBridged(void*,void*,void*,void*,void*,void*);
};
static void sweet_surf_log_once(const char*,unsigned) {}
'''
    h += between('enum {\n#ifdef NX769J_RESIDENT_IO\n\tkSweetSurfaceSetYCbCrMatrix','enum {\n\tkSweetSurfaceTrapIncrementUse')
    h += between('static IOReturn\nsweet_read_descriptor(IO','/* Map s for this client')
    h += between('static SweetSurface *\nsweet_surface_held_locked(OSArray','IOReturn\nIOSurfaceRootUserClient::trapLock')
    h += between('IOReturn\nIOSurfaceRootUserClient::clientClose(void)','/* Lock held. */')
    h += between('namespace nx_bulk {','\n#endif\n\nIOReturn\nIOSurfaceRootUserClient::externalMethod')
    h += '''\nIOReturn IOSurfaceRootUserClient::route(unsigned selector, IOExternalMethodArguments *args) {
    uint64_t arg0=args->scalarInput[0];
    switch(selector) {
'''
    h += between('\tcase kSweetSurfaceSetBulk:', '#endif\n\tcase kSweetSurfaceLimits:')
    h += ''' default:return -1;} }\n'''
    h += r'''
static IOReturn run(IOLock *l,OSArray *r,unsigned sel,IOExternalMethodArguments *args) {
 IOSurfaceRootUserClient c{l,r};return c.route(sel,args);
}

static vector<uint32_t> request(unsigned id,const string &key,uint64_t v) {
 vector<uint32_t> wire={id,0,0,0xd3,0x82000002,0x04000040,uint32_t(v),uint32_t(v>>32)};
 emitString(wire,key,true);return wire;
}
static int call(IOSurfaceRootUserClient &c,unsigned op,const vector<uint32_t>& data,uint32_t &seed) {
 IOExternalMethodArguments a{data.data(),unsigned(data.size()*4)};
 if(op!=54){a.structureOutput=&seed;a.structureOutputSize=4;}
 int r=c.route(op,&a);
 if(!r && op!=54)assert(a.structureOutputSize==4);
 return r;
}
static map<string,uint64_t> copyDict(IOSurfaceRootUserClient &c,unsigned &seed){
 uint8_t q[13]={11};uint32_t raw[4096]={};
 IOExternalMethodArguments a{q,13};a.structureOutput=raw;a.structureOutputSize=sizeof(raw);
 assert(c.route(10,&a)==0);
 if(!a.structureOutputSize)return {};
 assert(!raw[0] && !raw[2] && raw[3]==0xd3);
 seed=raw[1];
 const uint32_t *p=raw+4;
 auto *dict=dynamic_cast<OSDictionary*>(readItem(p));assert(dict);
 assert(p==raw+a.structureOutputSize/4);
 map<string,uint64_t> m;
 for(auto &kv:dict->items)m[kv.first]=dynamic_cast<Number*>(kv.second)->v;
 dict->release();return m;
}
static void resourceLimits(){
 vector<uint8_t> data(nx_values::maxBytes-12,0);
 vector<nx_values::Blob*> pending;
 while(auto *p=nx_values::Blob::make(data.data(),unsigned(data.size()))){
    pending.push_back(p);assert(nx_values::charged<=nx_values::budget);
 }
 assert(pending.size()==nx_values::budget/(nx_values::maxBytes+sizeof(nx_values::Blob)));
 for(auto *p:pending)p->release();
 assert(!nx_values::charged && !liveBuffers);
 auto valid=[](vector<uint32_t> raw){
    return nx_values::validate(reinterpret_cast<const uint8_t*>(raw.data()),unsigned(raw.size()*4),kOSSerializeArray);
 };
 assert(valid({0xd3,0x82000002,0x0b000001,0x8c000001}));
 assert(!valid({0xd3,0x82000002,0x0b000001,0x8c000002}));
 assert(!valid({0xd3,0x82000002,0x0b000001,0x8c000000}));
 assert(!valid({0xd3,0x82000001,0x0b000001}));
 assert(!valid({0xd3,0x82000001,0x8b000001,0}));
 assert(valid({0xd3,0x82000001,0x81000001,0x08000002,0x61,0x8a000002,0x1234}));
 assert(!valid({0xd3,0x82000001,0x81000001,0x08000002,0x6261,0x8a000002,0x1234}));
 assert(!valid({0xd3,0x82000001,0x8b000002}));
 assert(!valid({0xd3,0x82000001,0x84000020,0}));
 assert(!valid({0xd4,0x82000000}));
 vector<uint32_t> excessive={0xd3,0x82000004};
 for(unsigned i=0;i<4;i++){
    excessive.push_back(i==3?0x82000080u:0x02000080u);
    excessive.insert(excessive.end(),127,0x0b000001);excessive.push_back(0x8b000001);
 }
 assert(!valid(excessive));
}
static void descriptorTransfer(){
 SweetSurface s; SweetSurfaceRef ref{&s}; OSArray refs{&ref}; IOLock mutex;
 IOSurfaceRootUserClient c{&mutex,&refs};
 uint32_t seed=0;
 vector<uint32_t> data={11,0,0,0xd3,0x82000001,0x81000050};
 for(unsigned k=0;k<80;++k){
    emitString(data,string(45,'x')+to_string(k),false);
    data.insert(data.end(),{k==79?0x84000040u:0x04000040u,k,0});
 }
 Buf in,out;
 in.length=data.size()*4;out.length=0x4000;
 assert(in.length>4096 && in.length<=in.v.size());
 memcpy(in.v.data(),data.data(),in.length);
 // MIG passes a non-null in-band placeholder with zero inline bytes.
 IOExternalMethodArguments put{&seed,0};
 put.structureInputDescriptor=&in;put.structureOutput=&seed;put.structureOutputSize=4;
 put.structureInputSize=1;assert(c.route(9,&put)==kIOReturnBadArgument && !in.prepared);
 put.structureInputSize=0;
 in.prepError=kIOReturnBusy;
 assert(c.route(9,&put)==kIOReturnBusy && !in.completed && !s.values);
 in.prepError=0;in.shortRead=true;
 assert(c.route(9,&put)==kIOReturnIOError && in.completed==1 && !s.values);
 in.shortRead=false;in.completeError=kIOReturnBusy;
 assert(c.route(9,&put)==kIOReturnBusy && in.completed==2 && !s.values);
 in.completeError=0;
 assert(c.route(9,&put)==0 && seed==3 && in.prepared==3 && in.completed==3);
 uint8_t q[13]={11};
 IOExternalMethodArguments get{q,13};get.structureOutputDescriptor=&out;
 out.prepError=kIOReturnBusy;
 assert(c.route(10,&get)==kIOReturnBusy && !out.completed);
 out.prepError=0;out.shortWrite=true;
 assert(c.route(10,&get)==kIOReturnIOError && out.completed==1 && !get.structureOutputDescriptorSize);
 out.shortWrite=false;out.completeError=kIOReturnBusy;
 assert(c.route(10,&get)==kIOReturnBusy && out.completed==2 && !get.structureOutputDescriptorSize);
 out.completeError=0;
 assert(c.route(10,&get)==0 && out.prepared==3 && out.completed==3);
 assert(get.structureOutputDescriptorSize>4096 && get.structureOutputDescriptorSize==s.values->length);
 assert(!memcmp(out.v.data(),s.values->wire(),s.values->length));
 s.values->release();s.values=nullptr;
}
static void reservedKeys(){
 OSDictionary dict;
 Number original(7);
 dict.setObject("CreationProperties",&original);
 dict.setObject("IOSurfaceName",&original);
 dict.setObject("other",&original);
 auto apply=[&](unsigned op,const vector<uint32_t>& raw){
    assert(nx_values::apply(&dict,op,reinterpret_cast<const uint8_t*>(raw.data()+3),
        unsigned(raw.size()*4-12))==0);
 };
 apply(9,request(11,"CreationProperties",99));
 assert(dict.getObject("CreationProperties")==&original);
 vector<uint32_t> batch={11,0,0,0xd3,0x82000001,0x81000002};
 emitString(batch,"CreationProperties",false);batch.insert(batch.end(),{0x04000040,17,0});
 emitString(batch,"other",false);batch.insert(batch.end(),{0x84000040,9,0});
 apply(9,batch);
 assert(dict.getObject("CreationProperties")==&original && dict.getObject("other")!=&original);
 for(const char *key:{"IOSurfaceName","CreationProperties",""}){
    assert(nx_values::apply(&dict,11,reinterpret_cast<const uint8_t*>(key),unsigned(strlen(key)+1))==0);
    assert(dict.getObject("CreationProperties")==&original && dict.getObject("IOSurfaceName")==&original);
 }
 assert(dict.getCount()==2);
 vector<uint32_t> bridge={0,0,0,0xd3,0x82000001};
 emitString(bridge,"IOSurfaceName",true);
 apply(8,bridge);
 assert(!dict.getObject("IOSurfaceName") && dict.getObject("CreationProperties")==&original);
 dict.flushCollection();assert(original.users==1);
}
static void exercise(){
 resourceLimits();
 SweetSurface s; SweetSurfaceRef ref{&s}; OSArray refs{&ref},refs2{&ref},missing;
 IOLock m1,m2,m3;
 IOSurfaceRootUserClient a{&m1,&refs},b{&m2,&refs2},other{&m3,&missing};
 uint32_t seed=0,seen=0;
 vector<uint32_t> single=request(11,"keep",99),table={0,0,0,0xd3,0x82000001};
 emitString(table,"remove",true);
 {
    nx_values::Admission tokens[16];
    assert(tokens[15].ok && call(a,9,single,seed)==kIOReturnBusy && !s.values);
 }
 assert(call(other,9,single,seed)==kIOReturnNotFound && !s.values);
 assert(call(a,9,single,seed)==0 && seed==3);
 assert(copyDict(b,seen).at("keep")==99 && seen==seed);
 vector<uint32_t> batch={11,0,0,0xd3,0x82000001,0x81000002};
 emitString(batch,"keep",false);batch.insert(batch.end(),{0x04000040,17,0});
 emitString(batch,"remove",false);batch.insert(batch.end(),{0x84000040,28,0});
 assert(call(b,9,batch,seed)==0 && seed==5);
 auto x=copyDict(a,seen);assert(x.size()==2 && x.at("keep")==17 && x.at("remove")==28 && seed==seen);
 assert(call(a,54,table,seed)==0);
 auto clear=[&](IOSurfaceRootUserClient &c){return c.trapClearBridged((void*)11,&seed,nullptr,nullptr,nullptr,nullptr);};
 assert(clear(other)==kIOReturnNotFound);
 assert(clear(b)==0 && seed==7 && copyDict(b,seen)==x);
 s.store.v[0x98]=1;
 watched=&m1;acquisitions=0;
 assert(clear(a)==0 && seed==9 && !s.store.v[0x98] && acquisitions==1);
 watched=nullptr;
 x=copyDict(b,seen);assert(x.size()==1 && x.at("keep")==17 && seen==9);
 assert(s.store.v[0x28]>8);
 assert(a.trapClearBulk((void*)11,(void*)0x3fffff,nullptr,nullptr,nullptr,nullptr)==0);
 assert(copyDict(a,seen)==x && seen==9);
 uint8_t q[13]={11};uint32_t small=0;
 IOExternalMethodArguments bad{q,13};bad.structureOutput=&small;bad.structureOutputSize=4;
 assert(a.route(10,&bad)==kIOReturnNoSpace);
 bad.structureInput=single.data();bad.structureInputSize=single.size()*4;bad.structureOutputSize=3;
 assert(a.route(9,&bad)==kIOReturnNoSpace);
 bad.structureOutputSize=4;bad.scalarInputCount=1;
 assert(a.route(9,&bad)==kIOReturnBadArgument);
 bad.scalarInputCount=0;bad.structureInputSize=65537;assert(a.route(9,&bad)==kIOReturnBadArgument);
 Buf input;
 memcpy(input.v.data(),single.data(),single.size()*4);input.length=single.size()*4;
 bad.structureInput=nullptr;bad.structureInputSize=0;bad.structureInputDescriptor=&input;
 input.shortRead=true;assert(a.route(9,&bad)==kIOReturnIOError);
 input.shortRead=false;
 for(size_t i=0;i<single.size();i++){
   vector<uint32_t> cut(single.begin(),single.begin()+i);
   assert(call(a,9,cut,seed)!=0);
 }
 for(auto v:vector<vector<uint32_t>>{{11,0,0,0xd3,0x82ffffff},{11,0,0,0xd3,0x82000001,0x8c000000},
   {11,0,0,0xd3,0x82000001,0x81000001,0x0b000001,0x8b000001},
   {11,0,0,0xd3,0x82000001,0x8affffff},{11,0,0,0xd3,0x82000001,0x89000001,0},
   {11,0,0,0xd3,0x82000001,0x84000040,0,0}}){
   assert(call(a,9,v,seed)!=0);
 }
 auto tooDeep=vector<uint32_t>{11,0,0,0xd3};
 tooDeep.insert(tooDeep.end(),10,0x82000001);tooDeep.push_back(0x8b000001);
 assert(call(a,9,tooDeep,seed)==kIOReturnBadArgument);
 assert(call(a,54,single,seed)==kIOReturnBadArgument);
 assert(call(a,9,request(11,string(256,'x'),5),seed)==kIOReturnBadArgument);
 failAlloc=1;assert(call(a,9,single,seed)==kIOReturnNoMemory);
 failAlloc=2;assert(call(a,9,single,seed)==kIOReturnNoMemory);
 failSerial=true;assert(call(a,9,single,seed)==kIOReturnNoMemory);failSerial=false;
 failDecode=true;assert(call(a,9,single,seed)==kIOReturnNoMemory);failDecode=false;
 assert(copyDict(a,seen)==x && seen==9);
 assert(a.route(9,&bad)==0 && small==11 && copyDict(b,seen).at("keep")==99);
 unsigned char remove[17]={11};memcpy(remove+12,"keep",5);
 IOExternalMethodArguments erase{remove,17};erase.structureOutput=&seed;erase.structureOutputSize=4;
 assert(a.route(11,&erase)==0 && seed==13 && s.store.v[0x28]==8);
 assert(copyDict(b,seen).empty() && seen==13);
 assert(a.trapClearBulk((void*)11,(void*)0x3fffff,nullptr,nullptr,nullptr,nullptr)==0);
 assert(s.store.v[0x28]==8 && copyDict(b,seen).empty() && seen==13);
 remove[16]='!';assert(a.route(11,&erase)==kIOReturnBadArgument);
 unsigned expected=13;
 for(unsigned i=0;i<128;i++){
    assert(call(a,9,request(11,to_string(i),i),seed)==0);expected+=2;
 }
 assert(call(a,9,request(11,"overflow",1),seed)==kIOReturnNoSpace);
 assert(copyDict(b,seen).size()==128 && seen==expected);
 erase.structureInput=q;erase.structureInputSize=13;
 assert(a.route(11,&erase)==0 && copyDict(b,seen).empty() && seen==seed);
 expected+=2;
 vector<thread> jobs;
 for(unsigned i=0;i<4;i++)jobs.emplace_back([&,i]{
    uint32_t state=0;
    auto &c=i&1?a:b;
    for(unsigned n=0;n<250;n++){
      assert(call(c,9,request(11,to_string(i),n),state)==0 && (state&1));
      assert(copyDict(c,state).size()<=4);
      if(!(n%31))assert(call(c,54,table,state)==0);
    }
 });
 for(auto &job:jobs)job.join();
 x=copyDict(b,seen);assert(x.size()==4 && seen==expected+2000);
 for(auto &kv:x)assert(kv.second==249);
 uint32_t wrap=UINT32_MAX;memcpy(s.store.v.data()+0x20,&wrap,4);
 assert(call(a,9,single,seed)==0 && seed==1);
 // Stall the output copy, commit a different dictionary, then close
 // the reader. A previously retained snapshot must remain readable.
 Buf destination;
 IOExternalMethodArguments read{q,13};read.structureOutputDescriptor=&destination;
 destination.stallWrite=true;
 thread copying([&]{assert(a.route(10,&read)==0);});
 while(!destination.inside.load())this_thread::yield();
 assert(call(b,9,request(11,"keep",42),seed)==0 && seed==3);
 assert(a.clientClose()==0 && !a.fBridged && a.fValuesClosed && a.fEvents.closed);
 assert(call(a,54,table,seed)==kIOReturnNotFound && !a.fBridged);
 assert(call(a,9,single,seed)==kIOReturnNotFound);
 destination.resume=true;copying.join();
 uint32_t savedSeed=0;memcpy(&savedSeed,destination.v.data()+4,4);
 assert(savedSeed==1 && read.structureOutputDescriptorSize>20);
 assert(copyDict(b,seen).at("keep")==42 && seen==3);
 // A table arriving after clientClose cannot repopulate the released slot.
 Buf registration;
 memcpy(registration.v.data(),table.data(),table.size()*4);registration.length=table.size()*4;
 registration.stallRead=true;
 IOExternalMethodArguments late{};late.structureInputDescriptor=&registration;
 thread registering([&]{assert(b.route(54,&late)==kIOReturnNotFound);});
 while(!registration.inside.load())this_thread::yield();
 assert(b.clientClose()==0 && !b.fBridged);
 registration.resume=true;registering.join();assert(!b.fBridged);
 assert(s.refs==1 && s.values);
 s.values->release();s.values=nullptr;
 assert(!nx_values::charged && !liveBuffers && !nx_values::workers);
 puts("PASS metadata 9/10/11/54 and trap 8, caps, malformed input, seed wrap, 1000 writes, snapshot and close races");
}

static void put64(void* p,uint64_t x){memcpy(p,&x,8);}
int main(){
 descriptorTransfer();reservedKeys();assert(!liveObjects && !liveBuffers);
 exercise();assert(!liveObjects);
 SweetSurface s; SweetSurfaceRef ref{&s}; OSArray refs{&ref},absent{}; IOLock lock;
 IOSurfaceRootUserClient client{&lock,&refs};
 auto &page=s.store.v; fill(page.begin(),page.end(),0xa6); fill(page.begin()+0x34,page.begin()+0xb8,0);
 fill(page.begin()+0x28,page.begin()+0x2c,0);
 array<uint8_t,161> buf{}; uint8_t* in=buf.data()+1;
 memset(in,1,0x84);in[0x67]=0x79;put64(in+0x98,11);
 IOExternalMethodArguments args{in,160};
 const unsigned offsets[]={0,32,48,56,57,58,59,60,61,62,63,64,88,92,100,104,112,101,102,116,128,130};
 const unsigned lengths[]={32,16,8,1,1,1,1,1,1,1,1,24,4,8,1,8,4,1,1,12,2,2};
 auto set=[&](uint64_t mask,uint64_t size){put64(in+0x88,size);put64(in+0x90,mask);return run(&lock,&refs,27,&args);};
 auto clear=[&](uintptr_t mask){return client.trapClearBulk((void*)11,(void*)mask,nullptr,nullptr,nullptr,nullptr);};
 auto empty=page;
 for(unsigned i=0;i<22;i++){
    unsigned end=offsets[i]+lengths[i];
    assert(set(1u<<i,end-1)==kIOReturnBadArgument && page==empty);
    assert(set(1u<<i,end)==0);
    auto expected=empty;fill(expected.begin()+0x34+offsets[i],expected.begin()+0x34+end,1);expected[0x28]=8;
    assert(page==expected);assert(clear(1u<<i)==0 && page==empty);
 }
 assert(set(1u<<22,132)==kIOReturnBadArgument);assert(set(-1,132)==kIOReturnBadArgument);
 assert(set(1,133)==kIOReturnBadArgument && set(0,0)==0);
 for (unsigned n=0;n<192;n++) if(n!=160){args.structureInputSize=n;assert(set(1,132)==kIOReturnBadArgument);}
 args.structureInputSize=160;args.structureInputDescriptor=&s.store;
 assert(set(1,132)==kIOReturnBadArgument);args.structureInputDescriptor=nullptr;
 args.structureInput=nullptr;assert(set(1,132)==kIOReturnBadArgument);args.structureInput=in;
 assert(run(&lock,&absent,27,&args)==kIOReturnNotFound);
 assert(run(nullptr,&refs,27,&args)==kIOReturnNotFound);
 assert(run(&lock,nullptr,27,&args)==kIOReturnNotFound);
 s.state=nullptr;assert(set(1,132)==kIOReturnIOError && s.refs==1);s.state=&s.store;
 s.store.length=183;assert(set(1,132)==kIOReturnIOError && page==empty && s.refs==1);
 s.store.length=4096;
 put64(in+0x98,12);assert(set(1,132)==kIOReturnNotFound);put64(in+0x98,11);assert(page==empty);
 assert(set(0x3fffff,132)==0);assert(page[0x34+0x67]==0);assert(clear(1<<14)==0);
 assert(page[0x98]==0 && page[0x99]==1 && page[0x28]==8);
 uint32_t seed=0;assert(client.trapClearBridged((void*)11,&seed,nullptr,nullptr,nullptr,nullptr)==0);
 assert(seed==0xa6a6a6a9);memcpy(empty.data()+0x20,&seed,4);assert(page==empty);
 assert(client.trapClearBridged((void*)11,(void*)1,nullptr,nullptr,nullptr,nullptr)==kIOReturnBadArgument);
 seed+=2;memcpy(empty.data()+0x20,&seed,4);assert(page==empty);
 assert(client.trapClearBulk((void*)0x10000000bull,(void*)1,nullptr,nullptr,nullptr,nullptr)==kIOReturnBadArgument);
 IOExternalMethodArguments mat{};mat.scalarInputCount=2;mat.scalarInput[0]=11;mat.scalarInput[1]=17;
 assert(run(&lock,&refs,5,&mat)==0 && page[0x6e]==17);
 mat.scalarInput[1]=256;assert(run(&lock,&refs,5,&mat)==kIOReturnBadArgument && page[0x6e]==17);
 uint8_t cmd[13]={11};uint32_t out[5]={};
 IOExternalMethodArguments query{cmd,13};query.structureOutput=out;query.structureOutputSize=19;
 assert(run(&lock,&refs,10,&query)==kIOReturnNoSpace);query.structureOutputSize=20;
 assert(run(&lock,&refs,10,&query)==0 && query.structureOutputSize==20);
 assert(out[0]==0 && out[1]==seed && out[2]==0 && out[3]==0xd3 && out[4]==0x81000000);
 Buf desc;query.structureOutputDescriptor=&desc;
 assert(run(&lock,&refs,10,&query)==0 && query.structureOutputDescriptorSize==20 && !memcmp(desc.v.data(),out,20));
 assert(clear(0x3fffff)==0);assert(run(&lock,&refs,10,&query)==0 && query.structureOutputDescriptorSize==0);
 assert(page==empty && s.refs==1);
 vector<thread> workers;
 for(unsigned k=0;k<4;k++) workers.emplace_back([&,k]{
   IOLock other; OSArray clients{&ref};
   for(unsigned n=0;n<20000;n++){
     assert(nx_bulk::update(&other,&clients,11,1u<<k,in,132)==0);
     assert(nx_bulk::update(&other,&clients,11,1u<<k,nullptr,132)==0);
   }
 });
 for(auto &t:workers) {t.join();}
 assert(s.refs==1 && page==empty);
 refs.one=nullptr;assert(clear(0x3fffff)==kIOReturnNotFound && s.refs==1);
 printf("PASS 22 masks and partial lengths, malformed requests, trap 8/9, matrix, inline/descriptor dictionary, 160000 concurrent updates, release balance\n");
}
'''

    return h


class SurfaceBulk(unittest.TestCase):
    def test_bulk_and_clear(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)/'bulk.cpp'
            binary = source.with_suffix('.exe')
            source.write_text(fixture())
            compiler = os.getenv('CXX') or shutil.which('clang++') or shutil.which('g++')
            subprocess.run([compiler, '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror',
                            '-pthread', '-I', str(DISPLAY), *shlex.split(os.getenv('CXXFLAGS','')), '-UNDEBUG', str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=20)


if __name__ == '__main__':
    unittest.main()
