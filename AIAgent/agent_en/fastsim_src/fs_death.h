/*
 * Reaper movement prediction (the same computation as death_target_dir / death_turn_step / death_move_step / death_arrival /
 * Agent.death_escape_cont in tss_p2_agent.py; 2026-12-23). Same results as Python (checked by the "reaper prediction" line of check_fastsim.py).
 * Included from _tss_fastsim.c.
 */
#define DE_MAX 30
static const unsigned de_tan[8] = {0x1937, 0x4DA8, 0x88D4, 0xD218, 0x137EF, 0x1DEF3, 0x34BEC, 0xA270D};
static const int de_sin[64] = {
    0, 1608, 3216, 4821, 6424, 8022, 9616, 11204, 12785, 14359, 15924, 17479,
    19024, 20557, 22078, 23586, 25080, 26558, 28020, 29466, 30893, 32303, 33692, 35062,
    36410, 37736, 39040, 40320, 41576, 42806, 44011, 45190, 46341, 47464, 48559, 49624,
    50660, 51665, 52639, 53581, 54491, 55368, 56212, 57022, 57798, 58538, 59244, 59914,
    60547, 61145, 61705, 62228, 62714, 63162, 63572, 63944, 64277, 64571, 64827, 65043,
    65220, 65358, 65457, 65516};
typedef struct { int x, y, h, tm, alive; int box[4]; } Reaper;
typedef struct { Reaper d[DE_MAX]; int n, turn, speed; } Reapers;

static int de_target(int x, int y, int tx, int ty) {
    int neg_x = 0, neg_y = 0, k = 7, ang;
    unsigned d1 = (unsigned)(ty - y) & 0xFFFF, d3;
    if (ty < y) { neg_y = 1; d1 = (unsigned)(y - ty) & 0xFFFF; }
    if (tx == x) d3 = 0xFFFFFFFFu;
    else {
        unsigned d2 = (unsigned)(tx - x) & 0xFFFF;
        if (tx < x) { neg_x = 1; d2 = (unsigned)(x - tx) & 0xFFFF; }
        if (!d2) return -1;                              /* division by 0 in Python (only for out-of-range values) */
        d3 = (((d1 / d2) & 0xFFFF) << 16) | ((((d1 % d2) << 16) / d2) & 0xFFFF);
    }
    while (k >= 0 && d3 < de_tan[k]) k--;
    ang = (k + 1) * 8;
    if (neg_x) ang = 0x80 - ang;
    if (neg_y) ang = 0x100 - ang;
    return (ang << 7) & 0xFFFF;
}
static int de_turn(int h, int tgt, int turn) {
    int add;
    if (tgt == h) return h;
    if (h <= 0x4000) add = tgt > h && tgt < h + 0x4000;
    else add = tgt > h || tgt < h - 0x4000;
    h = (add ? h + turn : h - turn) & 0xFFFF;
    if (h & 0x8000) h = (add ? h - 0x8000 : h + 0x8000) & 0xFFFF;
    return h;
}
static void de_move(int *px, int *py, int h, int speed) {
    int d1 = (h >> 7) & 0x1FF, neg_x = 0, neg_y = 0, vx, vy;
    if (d1 > 0x80) { neg_y = 1; d1 = 0x100 - d1; }
    if (d1 == 0x40) { *py = (*py + (neg_y ? -speed : speed)) & 0xFFFF; return; }
    if (d1 > 0x40) { neg_x = 1; d1 = 0x80 - d1; }
    if (d1 == 0) { *px = (*px + (neg_x ? -speed : speed)) & 0xFFFF; return; }
    vy = (int)(((long long)de_sin[d1] * speed) >> 16);
    vx = (int)(((long long)de_sin[0x40 - d1] * speed) >> 16);
    *py = (*py + (neg_y ? -vy : vy)) & 0xFFFF;
    *px = (*px + (neg_x ? -vx : vx)) & 0xFFFF;
}
/* Advance one reaper by one frame (aiming at the player's previous-frame position (tx, ty)). 0 if it left the field and vanished, -1 if it cannot be computed */
static int de_step(Reapers *R, Reaper *d, int tx, int ty) {
    int x = d->x, y = d->y, tm = d->tm, h, t = de_target(x, y, tx, ty), fx;
    if (t < 0) return -1;
    h = de_turn(d->h, t, R->turn);
    de_move(&x, &y, h, R->speed);
    if (tm) tm--;
    else {
        tm = 0x77;
        R->turn = R->turn + 6 < 0x180 ? R->turn + 6 : 0x180;
        R->speed = R->speed + 4 < 0x100 ? R->speed + 4 : 0x100;
    }
    fx = (x - 0x4800) & 0xFFFF;
    if (!(0x3800 < y && y < 0xB800) || !(0x3800 < fx && fx < 0xA000)) {
        d->alive = 0;
        R->turn = R->turn + 12 < 0x180 ? R->turn + 12 : 0x180;
        R->speed = R->speed + 8 < 0x100 ? R->speed + 8 : 0x100;
        return 0;
    }
    d->x = x; d->y = y; d->h = h; d->tm = tm;
    return 1;
}
/* Read [((x, y, heading, dtimer), (ylo, yhi, xlo, xhi)), ...]. 1 = read, 0 = values C does not handle, -1 = exception */
static int de_parse(PyObject *lst, Reapers *R) {
    PyObject *f = PySequence_Fast(lst, "deaths must be a sequence");
    if (!f) return -1;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(f);
    int ok = n <= DE_MAX && R->turn >= 0 && R->turn <= 0xFFFF && R->speed >= 0 && R->speed <= 0xFFFF;
    R->n = (int)n;
    for (Py_ssize_t i = 0; ok > 0 && i < n; i++) {
        Reaper *d = &R->d[i];
        if (!PyArg_ParseTuple(PySequence_Fast_GET_ITEM(f, i), "(iiii)(iiii)", &d->x, &d->y, &d->h, &d->tm,
                              &d->box[0], &d->box[1], &d->box[2], &d->box[3])) { ok = -1; break; }
        d->alive = 1;
        if (d->h < 0 || d->h >= 0x8000 || d->tm < 0 || d->x < 0 || d->x > 0xFFFF || d->y < 0 || d->y > 0xFFFF) ok = 0;
    }
    Py_DECREF(f);
    return ok;
}

/* death_arrival(deaths, turn, speed, path, frames, freeze, inv, margin, me_box)
 *   -> [(hit_t or None, min_gap, min_t or None, exit_t or None), ...]. None for values C does not handle
 * path: (x, y) (staying still) or [(x, y), ...] (positions at t = 0..frames) */
static PyObject *py_death_arrival(PyObject *mod, PyObject *args) {
    PyObject *lst, *path, *pf = NULL, *res = NULL;
    Reapers R; int frames, freeze, inv, margin, mb[4], cx = 0, cy = 0, *pts = NULL, ok;
    if (!PyArg_ParseTuple(args, "OiiOiiii(iiii)", &lst, &R.turn, &R.speed, &path, &frames, &freeze, &inv, &margin,
                          &mb[0], &mb[1], &mb[2], &mb[3])) return NULL;
    ok = de_parse(lst, &R);
    if (ok < 0) return NULL;
    if (!ok || frames < 0) Py_RETURN_NONE;
    if (PyTuple_Check(path)) { if (!PyArg_ParseTuple(path, "ii", &cx, &cy)) return NULL; }
    else {
        if (!(pf = PySequence_Fast(path, "path must be a sequence"))) return NULL;
        if (PySequence_Fast_GET_SIZE(pf) < frames + 1) { Py_DECREF(pf); PyErr_SetString(PyExc_ValueError, "path too short"); return NULL; }
        pts = PyMem_Malloc(sizeof(int) * 2 * (size_t)(frames + 1));
        if (!pts) { Py_DECREF(pf); return PyErr_NoMemory(); }
        for (int t = 0; t <= frames; t++)
            if (!PyArg_ParseTuple(PySequence_Fast_GET_ITEM(pf, t), "ii", &pts[2 * t], &pts[2 * t + 1])) goto out;
    }
    int hit[DE_MAX], mg[DE_MAX], mt[DE_MAX], ex[DE_MAX];
    for (int i = 0; i < R.n; i++) { hit[i] = mt[i] = ex[i] = 0; mg[i] = 1 << 30; }
    for (int t = 1; t <= frames; t++) {
        int tx = pts ? pts[2 * t - 2] : cx, ty = pts ? pts[2 * t - 1] : cy;
        int px = pts ? pts[2 * t] : cx, py = pts ? pts[2 * t + 1] : cy, live = 0;
        for (int i = 0; i < R.n; i++) {
            Reaper *d = &R.d[i];
            if (!d->alive) continue;
            if (t > freeze) {
                int r = de_step(&R, d, tx, ty);
                if (r < 0) { res = Py_None; Py_INCREF(res); goto out; }
                if (!r) { ex[i] = t; continue; }
            }
            live = 1;
            if (hit[i]) continue;
            int g = box_gap(px, py, mb, d->x, d->y, d->box);
            if (g < mg[i]) { mg[i] = g; mt[i] = t; }
            if (g <= margin && t > inv) hit[i] = t;
        }
        if (!live) break;
    }
    if (!(res = PyList_New(R.n))) goto out;
    for (int i = 0; i < R.n; i++) {
        PyObject *a = hit[i] ? PyLong_FromLong(hit[i]) : (Py_INCREF(Py_None), Py_None);
        PyObject *b = mt[i] ? PyLong_FromLong(mt[i]) : (Py_INCREF(Py_None), Py_None);
        PyObject *c = ex[i] ? PyLong_FromLong(ex[i]) : (Py_INCREF(Py_None), Py_None);
        PyObject *q = Py_BuildValue("(NiNN)", a, mg[i], b, c);
        if (!q) { Py_CLEAR(res); goto out; }
        PyList_SET_ITEM(res, i, q);
    }
out:
    PyMem_Free(pts); Py_XDECREF(pf);
    return res;
}

/* death_escape(deaths, turn, speed, me, seq, moves, sp, look, freeze, inv, me_box, field(x0, x1, y0, y1)) -> number of frames (None: values not handled)
 * The computation of Agent.death_escape_cont: the maximum number of frames until a reaper arrives when, after the moves of seq, the player keeps moving in one of moves */
typedef struct { int t, x, y; Reapers R; } EscState;
static int de_run(EscState *s, const int *dirs, int nd, int is_seq, int sp, int L, int freeze, int inv, const int *mb, const int *f) {
    int k = 0;
    while (s->t <= L) {
        int tx = s->x, ty = s->y, b = dirs[k < nd ? k : nd - 1];
        if (b & 8) s->x = s->x + sp < f[1] ? s->x + sp : f[1];
        else if (b & 4) s->x = s->x - sp > f[0] ? s->x - sp : f[0];
        if (b & 1) s->y = s->y + sp < f[3] ? s->y + sp : f[3];
        else if (b & 2) s->y = s->y - sp > f[2] ? s->y - sp : f[2];
        k++;
        for (int i = 0; i < s->R.n; i++) {
            Reaper *d = &s->R.d[i];
            if (!d->alive) continue;
            if (s->t > freeze) {
                int r = de_step(&s->R, d, tx, ty);
                if (r < 0) return -1;
                if (!r) continue;
            }
            if (s->t > inv && box_gap(s->x, s->y, mb, d->x, d->y, d->box) <= 0) return s->t;
        }
        s->t++;
        if (is_seq && k >= nd) break;
    }
    return 0;                                            /* never arrived */
}
static PyObject *py_death_escape(PyObject *mod, PyObject *args) {
    PyObject *lst, *seq, *moves, *q;
    int turn, speed, sp, L, freeze, inv, mb[4], fd[4], sq[256], mv[16], ns, nm, ok, best = 0;
    EscState st;
    if (!PyArg_ParseTuple(args, "Oii(ii)OOiiii(iiii)(iiii)", &lst, &turn, &speed, &st.x, &st.y, &seq, &moves, &sp, &L, &freeze, &inv,
                          &mb[0], &mb[1], &mb[2], &mb[3], &fd[0], &fd[1], &fd[2], &fd[3])) return NULL;
    st.R.turn = turn; st.R.speed = speed; st.t = 1;
    ok = de_parse(lst, &st.R);
    if (ok < 0) return NULL;
    for (int j = 0; j < 2; j++) {
        int cap = j ? 16 : 256, *to = j ? mv : sq;
        if (!(q = PySequence_Fast(j ? moves : seq, "moves must be a sequence"))) return NULL;
        Py_ssize_t n = PySequence_Fast_GET_SIZE(q);
        if (n < 1 || n > cap) ok = 0;
        else for (Py_ssize_t i = 0; i < n; i++) to[i] = (int)PyLong_AsLong(PySequence_Fast_GET_ITEM(q, i));
        Py_DECREF(q);
        if (PyErr_Occurred()) return NULL;
        if (j) nm = (int)n; else ns = (int)n;
    }
    if (!ok) Py_RETURN_NONE;
    int r = de_run(&st, sq, ns, 1, sp, L, freeze, inv, mb, fd);
    if (r < 0) Py_RETURN_NONE;
    if (r) return PyLong_FromLong(r);
    if (st.t > L) return PyLong_FromLong(L + 1);
    for (int i = 0; i < nm; i++) {
        EscState s2 = st;
        r = de_run(&s2, &mv[i], 1, 0, sp, L, freeze, inv, mb, fd);
        if (r < 0) Py_RETURN_NONE;
        if (!r) return PyLong_FromLong(L + 1);
        if (r > best) best = r;
    }
    return PyLong_FromLong(best);
}
