// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverManager.h"
#include <assert.h>
#include <stdio.h>
extern const struct nx_driver_ops nx769j_driver_ops_display;
static unsigned qualified,started,retired,mask=1;
extern "C" bool nx769j_dpu_qualify_probe(void){++qualified;return true;}
extern "C" unsigned nx769j_dpu_pipe_mask(void){return mask;}
extern "C" volatile uint32_t nx769j_display_dpu_state=0;
extern "C" void nx769j_display_dpu_start(void){++started;nx769j_display_dpu_state=1u<<31;}
extern "C" void nx769j_display_dpu_retire(void){++retired;nx769j_display_dpu_state=0;}
int main(){const struct nx_driver_ops *o=&nx769j_driver_ops_display;
assert(o->advance(0,NX_DRIVER_PROBE,100)==1);assert(o->advance(0,NX_DRIVER_PROBE,100)==0);
assert(o->advance(0,NX_DRIVER_CONTROLLER,100)==1&&qualified==1);assert(o->advance(0,NX_DRIVER_PROTOCOL,100)==1);
assert(o->advance(0,NX_DRIVER_SERVICE,100)==1&&started==1);assert(o->advance(0,NX_DRIVER_READY,100)==1);
assert(o->quiesce(0,NX_DRIVER_READY,100)==1&&retired==1);puts("display adapter: DPU qualification, state publication and retirement passed");}
