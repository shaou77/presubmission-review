"""Make a copy of a Markdown manuscript with known errors planted, plus an answer key.

Used to measure how many errors the review actually catches (sensitivity) and, by reviewing the
untouched original too, how much it flags that is not wrong (false positives).

usage: python seed_errors.py paper.md -o seeded.md [--seed 7] [--types all|t1,t2] [--key key.json]

types (one error each):
  abstract_number   a number in the Abstract changed (now disagrees with the body)
  results_number    a number in Results changed where it is repeated elsewhere (text vs text/table)
  ci_outside        a point estimate moved outside its own confidence interval
  denominator       a cohort count changed in one place only
  direction_flip    direction word flipped in the Abstract (lower <-> higher, ...)
  method_number     a design parameter in Methods changed (now disagrees with Results)
  overclaim         a hedged claim in the Discussion turned into a causal/certain claim
  pct               an "n of N (p%)" percentage changed
"""
import argparse
import json
import os
import random
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numcheck as nc  # noqa: E402

ALL = ["abstract_number", "results_number", "ci_outside", "denominator",
       "direction_flip", "method_number", "overclaim", "pct"]
FLIPS = [("lower", "higher"), ("higher", "lower"), ("increased", "decreased"), ("decreased", "increased"),
         ("reduction", "increase"), ("benefit", "harm"), ("larger", "smaller"), ("smaller", "larger"),
         ("more biased", "less biased"), ("overestimated", "underestimated")]
OVERCLAIMS = [(r"\bwere compatible with\b", "confirmed"), (r"\bwas compatible with\b", "confirmed"),
              (r"\bsuggests?\b", "proves"), (r"\bmay\b", "will"), (r"\bassociated with\b", "caused"),
              (r"\bcould\b", "will"), (r"\blikely\b", "certainly")]


def mutate_number(tok, rng):
    s = tok.replace(",", "")
    neg = s.startswith(("-", "−"))
    core = s.lstrip("-−")
    if "." in core:
        ip, dp = core.split(".")
        if len(dp) >= 2 and dp[-1] != dp[-2]:
            dp = dp[:-2] + dp[-1] + dp[-2]
        else:
            d = len(dp)
            v = float(core) * rng.choice([1.15, 0.85]) or 0.1
            new = f"{v:.{d}f}"
            if new == core:
                new = f"{float(core) + 10 ** -d * 3:.{d}f}"
            ip, dp = new.split(".")
        out = ip + "." + dp
    else:
        out = str(int(core) + rng.choice([9, -9, 11]))
    if "," in tok and len(out.split(".")[0]) > 3:
        ip = out.split(".")[0]
        out = f"{int(ip):,}" + (("." + out.split(".")[1]) if "." in out else "")
    return ("−" if tok.startswith("−") else "-" if neg else "") + out


def body_text(lines, exclude_line):
    return " ".join(l.text for l in lines if l is not exclude_line and not nc.is_excluded(l.section))


def main():
    for s_ in (sys.stdout, sys.stderr):
        try:
            s_.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("md")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--types", default="all")
    ap.add_argument("--key")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    types = ALL if a.types == "all" else a.types.split(",")

    lines = nc.load(a.md)
    text_lines = [l for l in lines if not l.text.startswith("#") and l.text.strip()
                  and not nc.is_excluded(l.section)]
    used = set()
    key = []

    def pick(cands):
        cands = [c for c in cands if c[0].no not in used]
        if not cands:
            return None
        c = rng.choice(cands)
        used.add(c[0].no)
        return c

    def apply(kind, ln, start, end, new, note):
        old = ln.text
        ln.text = old[:start] + new + old[end:]
        key.append({"id": f"E{len(key) + 1}", "type": kind, "line": ln.no, "section": ln.section,
                    "original": old[max(0, start - 60):end + 60], "mutated": ln.text[max(0, start - 60):start + len(new) + 60],
                    "change": f"{old[start:end]!r} -> {new!r}", "note": note})

    def nums_in(ln, pred=lambda tok: True):
        return [(ln, m) for m in nc.TOKEN_NUM.finditer(ln.text) if nc.interesting(m.group(0)) and pred(m.group(0))]

    for kind in types:
        c = None
        if kind == "abstract_number":
            cands = []
            for ln in text_lines:
                if nc.is_abstract(ln.section):
                    rest = body_text(lines, ln)
                    cands += [x for x in nums_in(ln, lambda t: "." in t) if x[1].group(0) in rest]
            c = pick(cands)
            if c:
                ln, m = c
                apply(kind, ln, m.start(), m.end(), mutate_number(m.group(0), rng), "摘要数字与正文不符")
        elif kind == "results_number":
            cands = []
            for ln in text_lines:
                if nc.is_results(ln.section) and not ln.is_table:
                    rest = body_text(lines, ln)
                    cands += [x for x in nums_in(ln, lambda t: "." in t) if rest.count(x[1].group(0)) >= 1]
            c = pick(cands)
            if c:
                ln, m = c
                apply(kind, ln, m.start(), m.end(), mutate_number(m.group(0), rng), "结果数字与别处（摘要/表/讨论）不符")
        elif kind == "ci_outside":
            cands = []
            for ln in text_lines:
                if nc.is_results(ln.section):
                    for m in nc.CI_RE.finditer(ln.text):
                        if not m.group("gap"):
                            cands.append((ln, m))
            c = pick(cands)
            if c:
                ln, m = c
                lo, hi, est = nc.fnum(m.group("lo")), nc.fnum(m.group("hi")), m.group("est")
                d = nc.decimals(est)
                new = f"{hi + (hi - lo) * 0.6 + 10 ** -d:.{d}f}"
                apply(kind, ln, m.start("est"), m.end("est"), new, "点估计不在自身置信区间内")
        elif kind == "denominator":
            cands = []
            for ln in text_lines:
                if nc.is_results(ln.section) and not ln.is_table:
                    cands += [(ln, m) for m in re.finditer(r"\b\d{1,3},\d{3}\b(?=\s+(?:patients|participants|stays))", ln.text)]
            c = pick(cands)
            if c:
                ln, m = c
                apply(kind, ln, m.start(), m.end(), mutate_number(m.group(0), rng), "同一人数前后不一致")
        elif kind == "direction_flip":
            cands = []
            for ln in text_lines:
                if nc.is_abstract(ln.section) or re.search(r"conclusion", ln.section, re.I):
                    for w_, r_ in FLIPS:
                        cands += [(ln, m, r_) for m in re.finditer(r"\b" + w_ + r"\b", ln.text)]
            cands = [x for x in cands if x[0].no not in used]
            if cands:
                ln, m, r_ = rng.choice(cands)
                used.add(ln.no)
                apply(kind, ln, m.start(), m.end(), r_, "方向词与结果相反")
                c = True
        elif kind == "method_number":
            res = " ".join(l.text for l in lines if nc.is_results(l.section))
            cands = []
            for ln in text_lines:
                if re.search(r"method", ln.section, re.I):
                    cands += [x for x in nums_in(ln) if re.search(r"(?<![\d.])" + re.escape(x[1].group(0)) + r"(?![\d.])", res)]
            c = pick(cands)
            if c:
                ln, m = c
                apply(kind, ln, m.start(), m.end(), mutate_number(m.group(0), rng), "方法中的参数与结果部分不一致")
        elif kind == "overclaim":
            cands = []
            for ln in text_lines:
                if re.search(r"discussion|conclusion", ln.section, re.I):
                    for pat, rep in OVERCLAIMS:
                        cands += [(ln, m, rep) for m in re.finditer(pat, ln.text)]
            cands = [x for x in cands if x[0].no not in used]
            if cands:
                ln, m, rep = rng.choice(cands)
                used.add(ln.no)
                apply(kind, ln, m.start(), m.end(), rep, "推测被改成确定/因果结论（判断型错误）")
                c = True
        elif kind == "pct":
            cands = []
            for ln in text_lines:
                for rx in nc.PCT_RES:
                    cands += [(ln, m) for m in rx.finditer(ln.text)]
            c = pick(cands)
            if c:
                ln, m = c
                p = m.group("p")
                d = nc.decimals(p)
                apply(kind, ln, m.start("p"), m.end("p"), f"{float(p) + 7:.{d}f}", "百分比与 n/N 不符")
        if not c:
            print(f"skip {kind}: no suitable place", file=sys.stderr)

    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(l.text for l in lines) + "\n")
    kp = a.key or os.path.splitext(a.out)[0] + ".key.json"
    with open(kp, "w", encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=1)
    print(f"planted {len(key)} errors: " + ", ".join(k["type"] for k in key))
    print(f"wrote {a.out}\nwrote {kp}   (keep the key away from the reviewers)")


if __name__ == "__main__":
    main()
