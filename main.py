"""Futoshiki solver: bitmask domains, queue-driven propagation, MRV search.

Reads a batch of puzzles (T, then per puzzle N K, the grid, K inequalities
r1 c1 r2 c2 meaning grid[r1][c1] < grid[r2][c2]) from the single file in
/input and writes the solved grids to the matching file in /output.  With no
/input file it reads stdin and writes stdout, so the public sample command
works by hand.  Every puzzle has a unique solution; N is 4..8, T is 1..32.

Propagation alternates a work queue of cells whose domain just shrank
with a hidden-single scan, to a fixed point:
  * a singleton value is removed from every row/column peer;
  * an inequality a < b trims b to values above min(a) and a to values
    below max(b), so bounds travel through chains of empty cells;
  * a value with exactly one home in a row or column is placed there.
Initial domains are also clipped by each cell's longest inequality chain
(a cell below a chain of length L cannot hold a value <= L, and dually),
which makes the initial queue just the given cells.  Search branches on
the open cell minimising candidates / (1 + conflict activity + half its
inequality degree), trying the most-constraining value first, and copies
the small domain list per guess.
"""

import os
import sys

# Per-N tables, built once: row/column peers for every cell.
_PEERS = {}


def _peers(n):
    p = _PEERS.get(n)
    if p is None:
        p = []
        for r in range(n):
            for c in range(n):
                cell = r * n + c
                p.append(tuple(
                    [r * n + j for j in range(n) if j != c]
                    + [i * n + c for i in range(n) if i != r]
                ))
        _PEERS[n] = p
    return p


def solve(n, grid, ineq):
    """grid: flat list of N*N ints (0 empty). ineq: list of (a, b), a < b.
    Returns the flat solved list."""
    nn = n * n
    peers = _peers(n)
    less = [[] for _ in range(nn)]   # less[a]: cells that must exceed a
    more = [[] for _ in range(nn)]   # more[b]: cells that must be below b
    for a, b in ineq:
        less[a].append(b)
        more[b].append(a)

    # Longest inequality chain ending at / starting from each cell gives a
    # hard floor / ceiling for its value.
    below = [-1] * nn
    above = [-1] * nn

    def chain_down(a):
        v = below[a]
        if v < 0:
            v = 0
            for p in more[a]:
                w = chain_down(p) + 1
                if w > v:
                    v = w
            below[a] = v
        return v

    def chain_up(a):
        v = above[a]
        if v < 0:
            v = 0
            for q in less[a]:
                w = chain_up(q) + 1
                if w > v:
                    v = w
            above[a] = v
        return v

    full = (1 << (n + 1)) - 2  # bits 1..n
    dom0 = []
    for i in range(nn):
        g = grid[i]
        if g:
            dom0.append(1 << g)
        else:
            lo = chain_down(i) + 1
            hi = n - chain_up(i)
            dom0.append(full & (~0 << lo) & ((1 << (hi + 1)) - 1))

    degree = [len(less[i]) + len(more[i]) for i in range(nn)]
    units = ([[r * n + c for c in range(n)] for r in range(n)]
             + [[r * n + c for r in range(n)] for c in range(n)])

    def propagate(dom, queue):
        """Mutate dom to the propagation fixed point; False on contradiction.

        Alternates draining the queue of shrunk cells (singleton peer
        removal + inequality bounds) with a hidden-single scan: a value
        with exactly one home in a row or column is placed there.
        """
        while True:
            inq = bytearray(nn)
            for i in queue:
                inq[i] = 1
            while queue:
                a = queue.pop()
                inq[a] = 0
                da = dom[a]
                if da & (da - 1) == 0:  # singleton: clear it from peers
                    for p in peers[a]:
                        dp = dom[p]
                        if dp & da:
                            nd = dp & ~da
                            if not nd:
                                return False
                            dom[p] = nd
                            if not inq[p]:
                                inq[p] = 1
                                queue.append(p)
                # a < b: b keeps only values above min(a)
                lo_bits = ~0 << ((da & -da).bit_length())
                for b in less[a]:
                    db = dom[b]
                    nd = db & lo_bits
                    if nd != db:
                        if not nd:
                            return False
                        dom[b] = nd
                        if not inq[b]:
                            inq[b] = 1
                            queue.append(b)
                # c < a: c keeps only values below max(a)
                hi_bits = (1 << (da.bit_length() - 1)) - 1
                for c in more[a]:
                    dc = dom[c]
                    nd = dc & hi_bits
                    if nd != dc:
                        if not nd:
                            return False
                        dom[c] = nd
                        if not inq[c]:
                            inq[c] = 1
                            queue.append(c)
            placed = False
            for unit in units:
                seen = 0
                twice = 0
                for i in unit:
                    d = dom[i]
                    twice |= seen & d
                    seen |= d
                if seen != full:  # some value has no home in this unit
                    return False
                singles = seen & ~twice
                while singles:
                    bit = singles & -singles
                    singles ^= bit
                    for i in unit:
                        if dom[i] & bit:
                            if dom[i] != bit:
                                dom[i] = bit
                                queue.append(i)
                                placed = True
                            break
            if not placed:
                return True

    # Conflict activity per cell, bumped whenever a guessed value fails;
    # branching favours few candidates over high activity + inequality
    # degree (a dom/wdeg-style score, measured much better than plain MRV
    # on few-given, many-inequality 8x8 puzzles).
    activity = [0.0] * nn

    def search(dom):
        best = -1
        best_key = 1e18
        for i in range(nn):
            d = dom[i]
            if d & (d - 1):
                key = d.bit_count() / (1.0 + activity[i] + 0.5 * degree[i])
                if key < best_key:
                    best_key = key
                    best = i
        if best < 0:
            return dom
        # Most-constraining value first: the value still present in the
        # most peers is tried first (measured far better than ascending
        # or least-constraining on minimal unique puzzles).
        d = dom[best]
        peer_doms = [dom[p] for p in peers[best]]
        values = []
        while d:
            bit = d & -d
            d ^= bit
            values.append((-sum(1 for pd in peer_doms if pd & bit), bit))
        values.sort()
        for _, bit in values:
            nd = dom[:]
            nd[best] = bit
            if propagate(nd, [best]):
                got = search(nd)
                if got is not None:
                    return got
            activity[best] += 1.0
        return None

    dom = dom0
    if not propagate(dom, [i for i, g in enumerate(grid) if g]):
        return grid  # unreachable for a well-formed unique puzzle
    solved = search(dom)
    return [d.bit_length() - 1 for d in solved]


def run(data):
    nums = list(map(int, data.split()))
    if not nums:
        return b""
    pos = 1
    out = []
    for _ in range(nums[0]):
        n = nums[pos]
        k = nums[pos + 1]
        pos += 2
        nn = n * n
        grid = nums[pos:pos + nn]
        pos += nn
        ineq = []
        for _ in range(k):
            r1, c1, r2, c2 = nums[pos:pos + 4]
            pos += 4
            ineq.append((r1 * n + c1, r2 * n + c2))
        sol = solve(n, grid, ineq)
        for r in range(n):
            out.append(" ".join(map(str, sol[r * n:(r + 1) * n])))
    return ("\n".join(out) + "\n").encode()


def main():
    # Grading closes stdin and puts the batch in /input; a piped stdin is
    # the public sample being run by hand, so it wins when it has data.
    piped = b"" if sys.stdin.isatty() else sys.stdin.buffer.read()
    if piped.strip():
        sys.stdout.buffer.write(run(piped))
        return
    try:
        names = [x for x in os.listdir("/input") if x.endswith(".in")]
    except OSError:
        names = []
    if names:
        name = names[0]
        with open("/input/" + name, "rb") as f:
            data = f.read()
        result = run(data)
        out_name = name[:-3] + ".out" if name.endswith(".in") else name + ".out"
        os.makedirs("/output", exist_ok=True)
        with open("/output/" + out_name, "wb") as f:
            f.write(result)
    else:
        sys.stdout.buffer.write(run(piped))


if __name__ == "__main__":
    main()
