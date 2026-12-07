"""Deterministic consistency checks for a manuscript (the part of review a script does better than a reader).

usage:
  python numcheck.py MAIN [--extra SUPP ...] [--source CSV_OR_DIR ...] [-o OUT_PREFIX]

MAIN / --extra : .md / .txt / .docx  (main text first; supplement, table files as --extra)
--source       : result files (.csv/.tsv) or folders of them; numbers in Abstract/Results/tables
                 are looked up there
writes OUT_PREFIX.numcheck.md (readable) and OUT_PREFIX.numcheck.json

Checks
  C1  estimate outside its own interval, or lower bound > upper bound          (hard error)
  C2  ratio/difference CI vs P value or "significant" wording disagree         (flag, confirm by hand)
  C3  "n of N (p%)" / "n/N (p%)" percentage does not recompute                  (hard error)
  C4  table column "n (p)" cells imply different denominators                   (hard error / flag)
  C5  number in Abstract not found anywhere in the rest of the manuscript       (flag: may be derived)
  C6  number in Abstract/Results/tables not found in the source result files    (flag: may be derived)
"""
import argparse
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict

MINUS = "−"


# ------------------------------------------------------------------ loading
class Line:
    def __init__(self, file, no, text, section, is_table):
        self.file, self.no, self.text, self.section, self.is_table = file, no, text, section, is_table

    @property
    def loc(self):
        return f"{os.path.basename(self.file)}:{self.no}"


def load(path):
    ext = os.path.splitext(path)[1].lower()
    raw = []
    if ext == ".docx":
        import docx  # python-docx
        d = docx.Document(path)
        body = d.element.body
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        for child in body.iterchildren():
            tag = child.tag.split("}")[-1]
            if tag == "p":
                p = Paragraph(child, d)
                st = (p.style.name or "") if p.style is not None else ""
                m = re.match(r"Heading (\d)", st)
                raw.append(("#" * int(m.group(1)) + " " + p.text) if m else p.text)
            elif tag == "tbl":
                t = Table(child, d)
                for i, row in enumerate(t.rows):
                    raw.append("| " + " | ".join(c.text.replace("\n", " ") for c in row.cells) + " |")
                    if i == 0:
                        raw.append("|" + "---|" * len(row.cells))
                raw.append("")
    else:
        with open(path, encoding="utf-8-sig") as f:
            raw = f.read().splitlines()
    out, stack = [], []          # heading path, so "3.1 Cohorts" still counts as Results
    for i, t in enumerate(raw, 1):
        m = re.match(r"^(#{1,6})\s+(.*)", t)
        if m:
            level = len(m.group(1))
            stack = [s for s in stack if s[0] < level] + [(level, m.group(2).strip())]
        section = " / ".join(s[1] for s in stack)
        out.append(Line(path, i, t, section, t.lstrip().startswith("|")))
    return out


def norm(s):
    return s.replace(MINUS, "-").replace(",", "")


NUM = r"[-−]?\d[\d,]*(?:\.\d+)?"


def fnum(s):
    return float(norm(s))


def decimals(s):
    s = norm(s)
    return len(s.split(".")[1]) if "." in s else 0


def is_abstract(sec):
    return bool(re.search(r"abstract|摘要|highlights|what is new", sec, re.I))


def is_results(sec):
    return bool(re.search(r"result|结果", sec, re.I))


def is_excluded(sec):
    return bool(re.search(r"reference|参考文献|title page|declaration|acknowledg|致谢", sec, re.I))


# ------------------------------------------------------------------ findings
findings = []


def add(code, level, line, excerpt, detail):
    findings.append({"code": code, "level": level, "loc": line.loc, "section": line.section,
                     "excerpt": excerpt.strip()[:220], "detail": detail})


def ctx(text, a, b, pad=60):
    return text[max(0, a - pad):min(len(text), b + pad)]


# ------------------------------------------------------------------ C1 / C2 intervals
CI_RE = re.compile(
    r"(?P<est>" + NUM + r")%?"
    r"(?P<gap>(?:\s+[A-Za-z][A-Za-z\-]*){0,3})\s*"
    r"\(\s*(?P<label>[^()0-9\-−]{0,40}?(?:CI|interval|estimates|IQR|range|draws)?[^()0-9\-−]{0,12})?"
    r"(?P<lo>" + NUM + r")%?\s*(?P<sep>to|–|—|-|,|;)\s*(?P<hi>" + NUM + r")%?\s*\)")
RATIO_RE = re.compile(r"ratio|\bRR\b|\bOR\b|\bHR\b|odds|hazard", re.I)
DIFF_RE = re.compile(r"difference|percentage points|\bpoints\b|\bMD\b|\bRD\b", re.I)
P_RE = re.compile(r"\bP\s*(?:-value)?\s*[=<>≤≥:]\s*(0?\.\d+)", re.I)
SENT_SPLIT = re.compile(r"(?<=[.;])\s+(?=[A-Z(])")


def check_intervals(lines):
    for ln in lines:
        if is_excluded(ln.section):
            continue
        t = ln.text
        for m in CI_RE.finditer(t):
            if m.group("sep") == "," and not m.group("label"):
                continue          # "(3, 5)" lists, not intervals
            if m.group("gap") and re.search(r"\b(and|or|of|in|to|than|the|vs|versus)\b", m.group("gap")):
                continue          # number is not the estimate the interval belongs to
            try:
                est, lo, hi = fnum(m.group("est")), fnum(m.group("lo")), fnum(m.group("hi"))
            except ValueError:
                continue
            ex = ctx(t, m.start(), m.end(), 30)
            if lo > hi:
                add("C1", "硬错误", ln, ex, f"区间下限 {lo} 大于上限 {hi}")
            elif not (lo - 1e-9 <= est <= hi + 1e-9):
                add("C1", "硬错误", ln, ex, f"点估计 {est} 不在其区间 {lo}–{hi} 内")
            # C2: null-value logic
            before = t[max(0, m.start() - 80):m.start()]
            null = 1.0 if RATIO_RE.search(before) else 0.0 if DIFF_RE.search(before) else None
            if null is None or not (lo <= est <= hi):
                continue
            excludes = lo > null or hi < null
            sent = next((s for s in SENT_SPLIT.split(t) if m.group(0) in s), t)
            pm = P_RE.search(sent)
            if pm:
                p = float(pm.group(1))
                if excludes and p > 0.05:
                    add("C2", "提示", ln, ex, f"区间不含无效值 {null:g}，但同句 P = {p}")
                elif not excludes and p < 0.05:
                    add("C2", "提示", ln, ex, f"区间包含无效值 {null:g}，但同句 P = {p}")
            if excludes and re.search(r"\bno (significant|evidence|difference)|not significant|did not differ", sent, re.I):
                add("C2", "提示", ln, ex, f"区间不含无效值 {null:g}，但句中写的是无差异/不显著")
            if not excludes and re.search(r"(?<!not )(?<!no )\bsignificant(ly)?\b", sent, re.I) \
                    and not re.search(r"not significant|no significant", sent, re.I):
                add("C2", "提示", ln, ex, f"区间包含无效值 {null:g}，但句中写的是显著")


# ------------------------------------------------------------------ C3 percentages in prose
PCT_RES = [
    re.compile(r"(?P<n>\d[\d,]*)\s+(?:of|out of)\s+(?:the\s+|all\s+)?(?P<N>\d[\d,]*)\b[^().;]{0,40}?\(\s*(?P<p>\d+(?:\.\d+)?)\s*%"),
    re.compile(r"(?P<n>\d[\d,]*)\s*/\s*(?P<N>\d[\d,]*)\s*\(\s*(?P<p>\d+(?:\.\d+)?)\s*%"),
]


def pct_ok(n, N, p_str):
    if N == 0:
        return True
    d = decimals(p_str)
    tol = 0.5 * 10 ** -d + 1e-9
    return abs(100.0 * n / N - float(p_str)) <= tol


def check_prose_pct(lines):
    for ln in lines:
        if is_excluded(ln.section):
            continue
        for rx in PCT_RES:
            for m in rx.finditer(ln.text):
                n, N = int(norm(m.group("n"))), int(norm(m.group("N")))
                if n > N:
                    add("C3", "硬错误", ln, m.group(0), f"分子 {n} 大于分母 {N}")
                elif not pct_ok(n, N, m.group("p")):
                    add("C3", "硬错误", ln, m.group(0), f"{n}/{N} = {100*n/N:.2f}%，文中写 {m.group('p')}%")


# ------------------------------------------------------------------ C4 table denominators
CELL_RE = re.compile(r"^\s*(?P<n>\d[\d,]*)\s*\(\s*(?P<p>\d+(?:\.\d+)?)\s*%?\s*\)\s*$")
HDR_N_RE = re.compile(r"\b[nN]\s*=\s*([\d,]+)")


def tables(lines):
    cur = []
    for ln in lines + [Line("", 0, "", "", False)]:
        if ln.is_table:
            cur.append(ln)
        elif cur:
            yield cur
            cur = []


def split_row(t):
    return [c.strip() for c in t.strip().strip("|").split("|")]


def check_tables(lines):
    for tb in tables(lines):
        rows = [r for r in tb if not re.match(r"^\s*\|?\s*:?-{2,}", r.text)]
        if len(rows) < 3:
            continue
        header = split_row(rows[0].text)
        body = [(r, split_row(r.text)) for r in rows[1:]]
        table_pct = "%" in rows[0].text
        for ci in range(1, len(header)):
            hN = HDR_N_RE.search(header[ci])
            cells = []
            for r, cells_row in body:
                if ci >= len(cells_row):
                    continue
                m = CELL_RE.match(cells_row[ci])
                label = cells_row[0] if cells_row else ""
                if not m:
                    continue
                if not (table_pct or "%" in cells_row[ci] or re.search(r"%|n \(", label)):
                    continue
                cells.append((r, label, int(norm(m.group("n"))), m.group("p")))
            if not cells:
                continue
            if hN:
                N = int(norm(hN.group(1)))
                for r, label, n, p in cells:
                    if not pct_ok(n, N, p):
                        add("C4", "硬错误", r, f"{label}: {n} ({p})",
                            f"列「{header[ci]}」N = {N}：{n}/{N} = {100*n/N:.2f}%，表中写 {p}")
                continue
            # infer the denominator most cells agree on
            ranges = []
            for r, label, n, p in cells:
                pv, h = float(p), 0.5 * 10 ** -decimals(p)
                if pv - h <= 0 or n == 0:
                    ranges.append(None)
                    continue
                lo, hi = int(n * 100 / (pv + h)) + 1, int(n * 100 / (pv - h))
                ranges.append((lo, min(hi, lo + 5000)))
            cnt = Counter()
            for rg in ranges:
                if rg:
                    for v in range(rg[0], rg[1] + 1):
                        cnt[v] += 1
            usable = sum(1 for rg in ranges if rg)
            if not cnt or usable < 3:
                continue
            best, k = cnt.most_common(1)[0]
            if k < max(3, 0.6 * usable) or k == usable:
                continue
            for (r, label, n, p), rg in zip(cells, ranges):
                if rg and not (rg[0] <= best <= rg[1]):
                    add("C4", "硬错误", r, f"{label}: {n} ({p})",
                        f"列「{header[ci]}」多数单元格的分母约为 {best}，此格的百分比对应的分母在 {rg[0]}–{rg[1]}")


# ------------------------------------------------------------------ C5 abstract vs body, C6 vs source
TOKEN_NUM = re.compile(r"(?<![\w.\-−])" + NUM + r"(?![\w])")


def interesting(tok):
    s = norm(tok).lstrip("-")
    if "." in s:
        return True
    v = int(s) if s.isdigit() else 0
    if 1900 <= v <= 2099 and len(s) == 4:
        return False
    return v >= 10


def numbers(text):
    text = re.sub(r"\[[^\]]*\]|\([A-Z][a-z]+ (?:et al\.? )?\d{4}\)", " ", text)  # drop citations
    text = re.sub(r"\b(?:80|90|95|99)%\s*(?:CI|confidence|credible|central|of\b)", " ", text, flags=re.I)
    return [m.group(0) for m in TOKEN_NUM.finditer(text) if interesting(m.group(0))]


def check_abstract(lines):
    abs_lines = [l for l in lines if is_abstract(l.section) and not l.text.startswith("#")]
    rest = " ".join(l.text for l in lines if not is_abstract(l.section) and not is_excluded(l.section))
    body = {norm(n).lstrip("-") for n in numbers(rest)}
    for ln in abs_lines:
        for tok in numbers(ln.text):
            if norm(tok).lstrip("-") not in body:
                i = ln.text.find(tok)
                add("C5", "提示", ln, ctx(ln.text, i, i + len(tok), 50),
                    f"摘要中的 {tok} 在正文、补充材料中都找不到（若为推算值，如 1−0.75=25%，可忽略）")


def source_values(paths):
    vals = set()
    files = []
    for p in paths:
        files += sorted(glob.glob(os.path.join(p, "**", "*.csv"), recursive=True) +
                        glob.glob(os.path.join(p, "**", "*.tsv"), recursive=True)) if os.path.isdir(p) else [p]
    for f in files:
        with open(f, encoding="utf-8-sig", errors="replace") as fh:
            for tok in re.findall(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?", fh.read()):
                try:
                    v = float(tok)
                except ValueError:
                    continue
                for x in (v, 100 * v):
                    for d in range(0, 5):
                        vals.add(f"{round(x, d):.{d}f}".replace("-0.", "0.") if d else str(int(round(x))))
                        vals.add(f"{round(abs(x), d):.{d}f}" if d else str(int(round(abs(x)))))
    return vals, len(files)


def check_source(lines, src):
    vals, nfiles = source_values(src)
    if not vals:
        return 0
    for ln in lines:
        if not (is_abstract(ln.section) or is_results(ln.section) or ln.is_table) or ln.text.startswith("#"):
            continue
        if is_excluded(ln.section):
            continue
        missing = []
        for tok in numbers(ln.text):
            s = norm(tok).lstrip("-")
            if "." not in s and int(s) < 100:
                continue          # small integers: too many coincidences either way
            if s not in vals:
                missing.append(tok)
        if missing:
            add("C6", "提示", ln, ln.text,
                f"在源结果文件中找不到：{', '.join(dict.fromkeys(missing))}（推算值、手工录入或来自未提供的文件）")
    return nfiles


# ------------------------------------------------------------------ main
def main():
    for s_ in (sys.stdout, sys.stderr):
        try:
            s_.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("main")
    ap.add_argument("--extra", nargs="*", default=[])
    ap.add_argument("--source", nargs="*", default=[])
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    lines = []
    for p in [a.main] + a.extra:
        lines += load(p)
    check_intervals(lines)
    check_prose_pct(lines)
    check_tables(lines)
    check_abstract(load(a.main) + [l for p in a.extra for l in load(p)])
    nsrc = check_source(lines, a.source) if a.source else 0

    out = a.out or os.path.splitext(a.main)[0]
    order = {"硬错误": 0, "提示": 1}
    findings.sort(key=lambda f: (order[f["level"]], f["code"], f["loc"]))
    with open(out + ".numcheck.json", "w", encoding="utf-8") as f:
        json.dump(findings, f, ensure_ascii=False, indent=1)
    by = Counter((f["code"], f["level"]) for f in findings)
    with open(out + ".numcheck.md", "w", encoding="utf-8") as f:
        f.write(f"# 数字一致性核对（脚本）\n\n文件：{', '.join(os.path.basename(p) for p in [a.main] + a.extra)}；"
                f"源结果文件：{nsrc} 个\n\n")
        f.write("| 检查 | 级别 | 数量 |\n|---|---|---|\n")
        for (c, l), n in sorted(by.items()):
            f.write(f"| {c} | {l} | {n} |\n")
        f.write("\n")
        for i, x in enumerate(findings, 1):
            f.write(f"**N{i} · {x['code']} · {x['level']}** `{x['loc']}` （{x['section']}）\n"
                    f"> {x['excerpt']}\n\n{x['detail']}\n\n")
    print(f"findings: {len(findings)}  " + "  ".join(f"{c}/{l}:{n}" for (c, l), n in sorted(by.items())))
    print(f"wrote {out}.numcheck.md\nwrote {out}.numcheck.json")


if __name__ == "__main__":
    main()
