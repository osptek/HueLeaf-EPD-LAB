/* SPDX-License-Identifier: MIT */
#include "panel_fake.h"
#include <stdio.h>

static unsigned checks, services, polls, during, cancel_mode;
static bool disconnected, healthy = true;

#define CHECK(expr) do { ++checks; if (!(expr)) { \
    fprintf(stderr,"check failed at %d: %s\n", __LINE__, #expr); return 1; \
} } while (0)

uint64_t ce_now_us(void) { return panel_mock.us; }
void ce_service(void) { ++services; }
bool ce_board_ok(void) { return healthy; }
bool ce_connected(void) { return !disconnected; }

static bool poll(void)
{
    ++polls;
    if (panel_mock.scans && panel_mock.low) ++during;
    if (cancel_mode == 1) return true;
    if (cancel_mode == 2 && panel_mock.otp && !panel_mock.custom) return true;
    if (cancel_mode == 3 && panel_mock.scans && panel_mock.low) return true;
    return false;
}

/* Synthetic all-hold test banks. Geometry exercises the action routing
 * without a stored panel waveform. */
static size_t packet(uint8_t *p, unsigned units, unsigned count, bool two_banks)
{
    memcpy(p, "DW1", 3);
    p[3] = 7; p[4] = two_banks ? 2 : 1; p[5] = (uint8_t)count;
    size_t pos = 6;
    for (unsigned i = 0; i < p[4]; ++i) {
        p[pos++] = (uint8_t)units;
        memset(p+pos, 0, units*8u);
        pos += units*8u;
    }
    for (unsigned i = 0; i < count; ++i) {
        p[pos++] = (uint8_t)(i % p[4]);
        p[pos++] = 1;
        p[pos++] = 3; p[pos++] = 7; p[pos++] = 5; p[pos++] = 21; p[pos++] = 1;
    }
    return pos;
}

static void cold(void)
{
    memset(&panel,0,sizeof panel);
    memset(&panel_mock,0,sizeof panel_mock);
    memset(&edges,0,sizeof edges);
    healthy=true; disconnected=false;
    services = polls = during = cancel_mode = 0;
}

static int test_native(void)
{
    cold();
    CHECK(ce_panel_init() && ce_panel_idle() && panel_mock.command_count==0);
    static uint8_t frame[HLUT_PIXELS/2];
    memset(frame,0x11,sizeof frame);
    uint32_t h=hlut_fnv(frame,sizeof frame);
    CHECK(ce_panel_image(frame,sizeof frame-1,h,poll)==HLUT_IMAGE);
    CHECK(ce_panel_image(frame,sizeof frame,h+1,poll)==HLUT_CHECKSUM);
    frame[27]=0x44;
    CHECK(ce_panel_image(frame,sizeof frame,h,poll)==HLUT_IMAGE);
    CHECK(panel_mock.command_count==0);
    frame[27]=0x11;
    CHECK(ce_panel_image(frame,sizeof frame,h,poll)==HLUT_OK);
    CHECK(panel_mock.otp==1 && panel_mock.scans==0 && panel_mock.lut_count==0);
    CHECK(panel_mock.pon==1 && panel_mock.pof==1 && panel_mock.sleep_count==1);
    CHECK(panel_mock.ram_hz==PANEL_IDLE_HZ && !memcmp(panel_mock.ram,frame,sizeof frame));
    CHECK(services>1000 && ce_panel_idle() && !panel_mock.errors);
    cancel_mode=1;
    CHECK(ce_panel_image(frame,sizeof frame,h,poll)==HLUT_CANCELLED);
    CHECK(panel_mock.pon==1 && ce_panel_idle());
    return 0;
}

static int test_encoding(void)
{
    for (unsigned n=0; n<256; ++n) {
        uint8_t result=wire_field(n);
        unsigned inverse=0;
        const unsigned bit[] = {4,7,6,1,0,3,2,5};
        for (unsigned i=0; i<8; ++i) if (!(result & (1u<<bit[i]))) inverse |= 1u<<i;
        CHECK(inverse==n);
    }
    uint8_t bank[BANK_BYTES]={0};
    bank[0]=32;
    for (unsigned j=0; j<32; ++j) bank[1+j]=(uint8_t)(j%8);
    CHECK(make_table(bank));
    CHECK(dma[95]==wire_field(1) && dma[96]==wire_field(4));
    CHECK(dma[97]==wire_field(2*32+3*4));
    CHECK(dma[95+7*11]==wire_field(1));
    CHECK(dma[95+8*11]==wire_field(1));
    bank[0]=33;bank[33]=1;
    CHECK(!make_table(bank));
    memset(bank,0,sizeof bank);bank[0]=83;bank[250]=1;
    CHECK(!make_table(bank));
    bank[250]=0;
    CHECK(make_table(bank));
    CHECK(dma[10]==wire_field(83) && dma[98]==wire_field(83));
    CHECK(!memcmp(dma+7,dma+95+3*88,88));
    return 0;
}

static int test_flow(void)
{
    uint8_t bytes[1600];
    size_t n=packet(bytes,2,3,true);
    bytes[6+17+1]=1;
    hlut_program p;
    hlut_receipt r;
    CHECK(hlut_parse(&p,bytes,n)==HLUT_OK);
    cold();
    CHECK(ce_panel_init());
    CHECK(ce_panel_begin(7,13,poll)==HLUT_ARGUMENT);
    CHECK(ce_panel_begin(2,12,poll)==HLUT_ARGUMENT);
    CHECK(ce_panel_begin(7,12,poll)==HLUT_OK);
    CHECK(!ce_panel_idle() && panel_mock.otp==1);
    for (unsigned i=0; i<3; ++i) {
        uint64_t start=ce_now_us();
        CHECK(ce_panel_scan(&p,i,&r)==HLUT_OK);
        CHECK(r.scan==i+1 && r.busy_us==25000 && r.elapsed_us>=r.busy_us);
        CHECK(r.elapsed_us<=ce_now_us()-start && r.assertions==1 && r.releases==1 && r.ended_idle);
        CHECK(i==0 || r.elapsed_us>=r.busy_us+30000u);
        CHECK(panel_mock.ram_hz==12000000 && panel_mock.ram[0]==0x33);
        CHECK(panel_mock.ram[7*120+1]==0x31 && panel_mock.ram[7*120+2]==0x11);
        CHECK(panel_mock.ram[28*120+1]==0x33);
    }
    CHECK(panel_mock.lut_count==3 && panel_mock.scans==3 && during>60);
    CHECK(ce_panel_end()==HLUT_OK && ce_panel_idle());
    CHECK(panel_mock.pof==2 && panel_mock.pon==2 && !panel_mock.errors);

    /* Same bytes, distinct bank numbers. Both transitions must re-load and
     * include the pre-write guard in the measured scan interval. */
    bytes[6+17+1]=0;
    CHECK(hlut_parse(&p,bytes,n)==HLUT_OK);
    CHECK(ce_panel_begin(7,24,poll)==HLUT_OK);
    for(unsigned i=0; i<3; ++i) {
        CHECK(ce_panel_scan(&p,i,&r)==HLUT_OK);
        CHECK(i==0 || r.elapsed_us>=r.busy_us+30000u);
    }
    CHECK(panel_mock.lut_count==6 && panel_mock.scans==6);
    CHECK(ce_panel_end()==HLUT_OK && ce_panel_idle());

    n=packet(bytes,1,2,false);bytes[3]=4;
    CHECK(hlut_parse(&p,bytes,n)==HLUT_OK);
    CHECK(ce_panel_begin(4,24,poll)==HLUT_OK);
    CHECK(ce_panel_scan(&p,0,&r)==HLUT_OK && r.busy_us==12500);
    CHECK(ce_panel_scan(&p,1,&r)==HLUT_OK);
    CHECK(ce_panel_end()==HLUT_OK && !panel_mock.errors);
    return 0;
}

static int test_stream(void)
{
    cold();
    CHECK(ce_panel_init());
    uint8_t bytes[1600];
    size_t n=packet(bytes,2,210,false);
    hlut_program p;hlut_receipt r;
    CHECK(hlut_parse(&p,bytes,n)==HLUT_OK);
    panel_mock.us=UINT32_MAX-UINT64_C(53000000);
    CHECK(ce_panel_begin(7,24,poll)==HLUT_OK);
    for(unsigned part=0;part<16;part++)
        for(unsigned i=0;i<210;i++){
            if(ce_panel_scan(&p,i,&r)!=HLUT_OK || r.scan!=i+1 || r.busy_us!=25000)
                return 1;
        }
    CHECK(panel_mock.otp==1 && panel_mock.scans==3360 && panel_mock.lut_count==1);
    CHECK(panel_mock.ram_hz==24000000 && panel_mock.pof==1);
    CHECK(ce_panel_scan(&p,0,&r)==HLUT_STREAM);
    CHECK(ce_panel_end()==HLUT_OK && panel_mock.pof==2 && ce_panel_idle());
    CHECK(!panel_mock.errors);
    n=packet(bytes,2,1,false);
    CHECK(hlut_parse(&p,bytes,n)==HLUT_OK);
    CHECK(ce_panel_begin(7,24,poll)==HLUT_OK);
    CHECK(ce_panel_scan(&p,0,&r)==HLUT_OK);
    bytes[7]=1;
    CHECK(ce_panel_scan(&p,0,&r)==HLUT_STREAM);
    CHECK(ce_panel_end()==HLUT_OK && !panel_mock.errors);
    return 0;
}

static int test_raster(void)
{
    cold();
    CHECK(ce_panel_init());
    static uint8_t bytes[HLUT_DW2_BYTES];
    packet(bytes,1,1,false);
    bytes[2]='2'; bytes[16]=HLUT_RAW;
    memset(bytes+17,0xff,HLUT_RAW_BYTES);
    hlut_program p;hlut_receipt r;
    CHECK(hlut_parse(&p,bytes,17+HLUT_RAW_BYTES)==HLUT_OK);
    CHECK(ce_panel_begin(7,24,poll)==HLUT_OK);
    CHECK(ce_panel_scan(&p,0,&r)==HLUT_OK);
    CHECK(panel_mock.ram[0]==0x77 && panel_mock.ram[28799]==0x77);
    bytes[16]=HLUT_RLE;bytes[17]=146;bytes[18]=1;
    memset(bytes+19,0xff,400);
    bytes[419]=(31u<<3)|1u;bytes[420]=168;
    CHECK(hlut_parse(&p,bytes,421)==HLUT_OK);
    CHECK(ce_panel_scan(&p,0,&r)==HLUT_OK);
    CHECK(panel_mock.ram[28699]==0x77 && panel_mock.ram[28799]==0x11);
    CHECK(ce_panel_end()==HLUT_OK && !panel_mock.errors);
    return 0;
}

static int test_errors(void)
{
    uint8_t bytes[80];
    size_t n=packet(bytes,2,2,false);
    hlut_program p;hlut_receipt r;
    CHECK(hlut_parse(&p,bytes,n)==HLUT_OK);
    for (unsigned k=0;k<13;++k) {
        cold();
        CHECK(ce_panel_init());
        CHECK(ce_panel_begin(7,24,poll)==HLUT_OK);
        switch(k){
            case 0: panel_mock.no_busy=true;break;
            case 1: panel_mock.double_busy=true;break;
            case 2: panel_mock.stuck_busy=true;break;
            case 3: panel_mock.force_short=true;break;
            case 4: panel_mock.busy_override=90000;break;
            case 5: panel_mock.no_ram=true;break;
            case 6: panel_mock.no_lut=true;break;
            case 7: disconnected=true;break;
            case 8: cancel_mode=3;break;
            case 9: healthy=false;break;
            case 10: panel_mock.pof_stuck=true;break;
            case 11: panel_mock.pof_once=true;break;
            case 12: panel_mock.no_sleep=true;break;
        }
        hlut_status step=ce_panel_scan(&p,0,&r);
        if (k==8) {
            CHECK(step==HLUT_OK && r.scan==1 && r.busy_us==25000);
            CHECK(ce_panel_scan(&p,1,&r)==HLUT_CANCELLED);
            CHECK(panel_mock.scans==1);
        } else if(k>=10){
            CHECK(step==HLUT_OK);
        } else {
            CHECK(step==(k==7?HLUT_CANCELLED:HLUT_DRIVER));
            CHECK(ce_panel_scan(&p,1,&r)!=HLUT_OK);
        }
        hlut_status rc=ce_panel_end();
        if(k==10){
            CHECK(rc==HLUT_POWER_UNKNOWN && !ce_panel_idle());
            CHECK(!ce_panel_init() && ce_panel_begin(7,24,poll)==HLUT_POWER_UNKNOWN);
        }else if(k==2 || k>=11){
            CHECK(rc==HLUT_DRIVER && ce_panel_idle());
        }else{
            CHECK(rc==HLUT_OK && ce_panel_idle());
        }
        CHECK(!panel_mock.errors);
    }
    cold();
    CHECK(ce_panel_init());panel_mock.no_pon=true;
    CHECK(ce_panel_begin(7,24,poll)==HLUT_DRIVER);
    CHECK(ce_panel_end()==HLUT_OK && ce_panel_idle() && panel_mock.pof==1);
    cancel_mode=1;
    CHECK(ce_panel_begin(7,24,poll)==HLUT_CANCELLED);
    CHECK(ce_panel_end()==HLUT_OK && ce_panel_idle());
    cold();
    CHECK(ce_panel_init());cancel_mode=2;
    CHECK(ce_panel_begin(7,24,poll)==HLUT_CANCELLED);
    CHECK(ce_panel_end()==HLUT_OK && ce_panel_idle() && panel_mock.pof==1);
    return 0;
}

int main(void)
{
    if(test_native()||test_encoding()||test_flow()||test_stream()||
       test_raster()||test_errors())return 1;
    printf("%u checks passed, including 16 segments / 3360 synthetic scans\n",checks);
    return 0;
}
