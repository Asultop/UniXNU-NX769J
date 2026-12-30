// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../gpu/Nx769jGpuAdapter.h"
#include <assert.h>
#include <stdio.h>
struct Mock { unsigned calls[8],fail,fail_recover,step; } mock;
static int probe(void *,const struct nx769j_gpu_contract *c){++mock.calls[0];return c->chip_id==0x43051401u&&c->gpucc_base==0x03d90000ULL?1:0;}
static int power(void *){++mock.calls[1];return mock.fail==1?0:1;}
static int firmware(void *,int zap){++mock.calls[2+zap];return mock.fail==(3u+zap)?0:1;}
static int smmu(void *){++mock.calls[4];return mock.fail==4?0:1;}
static int fence(void *,uint32_t timeout){++mock.calls[5];return timeout==200&&mock.fail==5?0:1;}
static int recover(void *){++mock.calls[6];return mock.fail_recover?0:1;}
static int quiesce(void *){++mock.calls[7];return mock.fail==7?0:1;}
static void setup(){mock={};}
int main(){
    struct nx769j_gpu_backend b={&mock,probe,power,firmware,smmu,fence,recover,quiesce};
    // The production adapter receives its backend through the same process;
    // install it by the test-only context contract below.
    nx769j_gpu_test_install(&b);
    assert(nx769j_gpu_adreno750_contract.smmu_base==0x03da0000ULL);
    assert(nx769j_gpu_adreno750_contract.gpu_base==0x03d00000ULL);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_PROBE,100)==1);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_POWER,100)==1);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_CONTROLLER,100)==1);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_FIRMWARE,100)==1);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_PROTOCOL,100)==1);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_SERVICE,100)==1);
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_READY,100)==1);
    assert(nx769j_gpu_recover_once()==1);
    struct nx769j_gpu_state s;assert(nx769j_gpu_state_snapshot(&s)&&s.phase==NX_GPU_READY&&s.recoveries==1&&s.fence==1);
    assert(nx769j_driver_ops_gpu.quiesce(0,NX_DRIVER_READY,100)==1);assert(s.phase==NX_GPU_READY);
    setup();nx769j_gpu_test_install(&b);mock.fail_recover=1;
    assert(nx769j_driver_ops_gpu.advance(0,NX_DRIVER_PROBE,100)==0); // retired owner cannot rebind
    puts("Adreno750 GPU adapter contract passed");
}
