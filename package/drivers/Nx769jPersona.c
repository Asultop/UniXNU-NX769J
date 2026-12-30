// SPDX-License-Identifier: BSD-2-Clause-Patent
// On 24A446, the ephemeral boot skips native user initialization.
// That path needs a fallback before task_bank_init. Persistent Data
// uses native registrations and the process bindings provided by XNU.
// A fixed user agent can have UID 0 and a mobile session at the same time.
#include <sys/param.h>
#include <sys/errno.h>
#include <sys/proc_internal.h>
#include <sys/persona.h>
#include <sys/systm.h>
#include <sys/kauth.h>
#include <pexpert/pexpert.h>

#define NX_PERSONA_SYSTEM 99
#define NX_PERSONA_MOBILE 1000
#define NX_PERSONA_PROXY  1001
#define NX_MOBILE_UID     501
#define NX_MOBILE_LOGIN   "FEEDEEEE-DDDD-CCCC-BBBB-0000000001F5"
static int nx_persona_ready;
static bool nx_persona_persistent;

static bool
nx_persona_matches(struct persona *p, persona_type_t type, uid_t uid, const char *login)
{
	return persona_get_type(p) == (int)type && persona_get_uid(p) == uid &&
	    !strcmp(p->pna_login, login);
}

static int
nx_persona_check(struct persona *p, persona_type_t type, uid_t uid, const char *login)
{
	int error = nx_persona_matches(p, type, uid, login) ? 0 : EEXIST;
	persona_put(p);
	return error;
}

static int
nx_persona_create(uid_t id, const char *login, persona_type_t type, uid_t uid)
{
	struct persona *existing = persona_lookup(id);
	if (existing) {
		return nx_persona_check(existing, type, uid, login);
	}
	int error = 0;
	struct persona *persona = persona_alloc(id, login, type, NULL, uid, &error);
	if (persona == NULL) {
		return error ? error : EINVAL;
	}
	error = persona_init_begin(persona);
	persona_init_end(persona, error);
	if (error) {
		persona_put(persona);
		existing = persona_lookup(id);
		if (existing) {
			return nx_persona_check(existing, type, uid, login);
		}
		return error;
	}
	return 0;
}

static int
nx_persona_bootstrap(void)
{
	if (__atomic_load_n(&nx_persona_ready, __ATOMIC_ACQUIRE)) {
		return 0;
	}
	uint32_t hfs = 0;
	(void)PE_parse_boot_argn("nx-hfs", &hfs, sizeof(hfs));
	int error = 0;
	if (!hfs) {
		error = nx_persona_create(NX_PERSONA_SYSTEM, "system", PERSONA_SYSTEM, 0);
	}
	if (!error && !hfs) {
		error = nx_persona_create(NX_PERSONA_MOBILE, NX_MOBILE_LOGIN, PERSONA_DEFAULT, NX_MOBILE_UID);
	}
	if (!error && !hfs) {
		error = nx_persona_create(NX_PERSONA_PROXY, "systemproxy", PERSONA_SYSTEM_PROXY, 0);
	}
	if (!error) {
		__atomic_store_n(&nx_persona_persistent, hfs != 0, __ATOMIC_RELAXED);
		__atomic_store_n(&nx_persona_ready, 1, __ATOMIC_RELEASE);
		if (hfs) {
			printf("NX769J persona ready native=1 fallback=0\n");
		} else {
			printf("NX769J persona ready system=%d mobile=%d proxy=%d\n",
			    NX_PERSONA_SYSTEM, NX_PERSONA_MOBILE, NX_PERSONA_PROXY);
		}
	} else {
		printf("NX769J persona bootstrap error=%d\n", error);
	}
	return error;
}

void
nx769j_persona_ensure(proc_t p)
{
	if (p == NULL || nx_persona_bootstrap()) {
		return;
	}
	/* Do not infer or replace a native session from the POSIX UID.
	 * This also covers the early boot task before registration. */
	if (__atomic_load_n(&nx_persona_persistent, __ATOMIC_RELAXED)) {
		return;
	}
	uid_t uid = proc_getuid(p);
	uid_t want = (uid == NX_MOBILE_UID) ? NX_PERSONA_MOBILE : NX_PERSONA_SYSTEM;
	if (proc_persona_id(p) == want) {
		if (p->p_comm[0] == 'l' && p->p_comm[1] == 's' &&
		    p->p_comm[2] == 'd' && p->p_comm[3] == '\0') {
			printf("NX769J persona keep pid=%d proc=%u current=%u\n",
			    proc_pid(p), proc_persona_id(p), current_persona_get_id());
		}
		return;
	}
	if (proc_transstart(p, 0, 0) != 0) {
		printf("NX769J persona transit pid=%d name=%.16s\n", proc_pid(p), p->p_comm);
		return;
	}
	struct persona *persona = persona_lookup(want);
	int error = ESRCH;
	if (persona) {
		bool mobile = want == NX_PERSONA_MOBILE;
		if (nx_persona_matches(persona, mobile ? PERSONA_DEFAULT : PERSONA_SYSTEM,
		    mobile ? NX_MOBILE_UID : 0, mobile ? NX_MOBILE_LOGIN : "system")) {
			/* XNU consumes this reference even if adoption fails. */
			error = persona_proc_adopt(p, persona, NULL);
		} else {
			persona_put(persona);
			error = EEXIST;
		}
	}
	proc_transend(p, 0);
	if (error) {
		printf("NX769J persona adopt pid=%d uid=%u want=%u error=%d\n",
		    proc_pid(p), uid, want, error);
	} else if (uid == NX_MOBILE_UID || proc_pid(p) <= 1) {
		printf("NX769J persona adopt pid=%d name=%.16s uid=%u persona=%u current=%u\n",
		    proc_pid(p), p->p_comm, uid, want, current_persona_get_id());
	}
}
