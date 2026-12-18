#ifndef NX769J_CHARGER_PROOF_H
#define NX769J_CHARGER_PROOF_H

// Little-endian PIL1, only for a current-boot handoff from the trusted loader.
#define NX769J_CHARGER_MAGIC 0x314C4950U

typedef struct {
  unsigned int Offset;
  unsigned int Words[85];
} NX769J_CHARGER_BASELINE;

typedef struct {
  unsigned long long Generation;
  unsigned long long Revision;
  unsigned int Magic;
  unsigned int Slot;
  NX769J_CHARGER_BASELINE Baseline;
} NX769J_CHARGER_PROOF;

typedef char NX769J_CHARGER_PROOF_SIZE_CHECK[
  (sizeof (NX769J_CHARGER_PROOF) == 368 && sizeof (NX769J_CHARGER_BASELINE) == 344) ? 1 : -1];

#endif
