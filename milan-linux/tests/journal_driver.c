// SPDX-License-Identifier: Apache-2.0
#include "model_update.h"
#include "nvm_klj2.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define AECP_ENTITY_SHAPE_ONLY
#include "aecp_entity_gen.h"
static const struct aecp_name_run names[] = AECP_ENTITY_NAME_RUNS_INIT;
// config/'s model: each stream port's first AUDIO_CLUSTER, the inputs' then the outputs', whose ports have as
// many clusters as the inputs' (milan-ctrld reads them from its descriptors)
#define IN0 MILAN_NVM3_MAPIN_ENTRIES_0
#define IN1 (IN0 + MILAN_NVM3_MAPIN_ENTRIES_1)
#define IN2 (IN1 + MILAN_NVM3_MAPIN_ENTRIES_2)
#define IN3 (IN2 + MILAN_NVM3_MAPIN_ENTRIES_3)
static const uint16_t port_base[] = {0, IN0, IN1, IN2, IN3, IN3 + IN0, IN3 + IN1, IN3 + IN2};
static uint8_t held[NVM_IMG_LEN];
static enum nvm_apply apply(void *ctx, unsigned g, unsigned k, const uint8_t *p, unsigned n)
{
	(void)ctx;
	struct nvm_rec r=nvm_rec_of(g,k);
	if (!r.ok || n != r.plen) return NVM_REFUSED;
	memcpy(held+r.off,p,n);
	return NVM_APPLIED;
}
static int latch(void *ctx, unsigned g, unsigned k, uint8_t *p, unsigned n)
{
	(void)ctx;
	struct nvm_rec r=nvm_rec_of(g,k);
	memcpy(p,held+r.off,n);
	return 1;
}
static enum nvm_apply settle(void *ctx) { (void)ctx; return NVM_APPLIED; }
static int rollback(void *ctx, enum nvm_walk w) { (void)ctx; (void)w; return 0; }
static void report(const char *s) { puts(s); }
uint32_t milan_nvm_entity_id_lo = 0xfe000002u, milan_nvm_entity_id_hi = 0x020000ffu;
uint32_t milan_nvm_model_id_lo = MILAN_NVM_SHAPE_MODEL_ID_LO, milan_nvm_model_id_hi = MILAN_NVM_SHAPE_MODEL_ID_HI;
int main(int argc, char **argv)
{
	if (argc != 2) return 2;
	const struct nvm_state state = {.apply=apply,.latch=latch,.settle=settle,.rollback=rollback};
	const struct model_update_target target = {&state,names,sizeof names/sizeof names[0],report,port_base,4};
	int rc = model_update_import(argv[1], NVM_MODEL_ID, &target);
	printf("import=%d\n", rc);
	if (rc > 0) {
		uint8_t *image=malloc(NVM_JOURNAL_SIZE);
		FILE *f=fopen(argv[1],"rb");
		if (image == NULL || f == NULL || fread(image,1,NVM_JOURNAL_SIZE,f) != NVM_JOURNAL_SIZE ||
		    nvm_klj2_check(image,NVM_SLOT_BYTES) != NVM_VD_OK) return 2;
		fclose(f); free(image);
	}
	return rc < 0 ? 1 : 0;
}
