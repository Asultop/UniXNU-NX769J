/* SPDX-License-Identifier: MIT */
/* Recognise the EDL request line on the normal CDC console. The console is not
 * an interpreter: this matcher only decides when the worker hands the
 * controller to the EDL exchange the panic screen already uses. */
#ifndef NX769J_EDL_REQUEST_H
#define NX769J_EDL_REQUEST_H
#define NX_EDL_REQUEST_LINE "NX769J EDL PREPARE"
struct nx_edl_request_state {
    unsigned used, bad, full;
};

static inline void nx_edl_request_reset(struct nx_edl_request_state *s)
{
    s->used = s->bad = s->full = 0;
}

/* Returns 1 on the line terminator that completes the request line. Trailing
 * characters, a short line or a mismatch keep it at 0. Only CR is ignored. */
static inline int nx_edl_request_byte(struct nx_edl_request_state *s, unsigned c)
{
    if (c == '\r') return 0;
    if (c == '\n') {
        int hit = !s->bad && s->full;
        nx_edl_request_reset(s);
        return hit;
    }
    if (s->bad || c < 32 || c > 126) { s->bad = 1; return 0; }
    if (s->used == sizeof(NX_EDL_REQUEST_LINE) - 1) { s->bad = 1; return 0; }
    if (c != (unsigned char)NX_EDL_REQUEST_LINE[s->used]) { s->bad = 1; return 0; }
    if (++s->used == sizeof(NX_EDL_REQUEST_LINE) - 1) s->full = 1;
    return 0;
}
#endif
