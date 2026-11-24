#!/usr/bin/env python3
"""Validate the hand-written rephrased variants and write data/rephrased.json.

Source: build/rephrase/manual/b*.json, keyed by question id. Each value is
    [question_da, question_en, [correct_da, correct_en], [wrong_da, wrong_en], ...]
with the correct choice always first. The choices are shuffled deterministically
(seeded by the variant id) before the keys A/B/C are given out.

Output (the contract in REPHRASE_CONTENT_PLAN.md, "Contract for the quiz UI"):
    data/rephrased.json = {"meta": {...}, "items": {question_id: [variant, ...]}}
Run python3 tools/build_data.py afterwards to write data/bundle-rephrased.js.

Usage:  python3 tools/rephrase_assemble.py
"""
import datetime
import json
import pathlib
import random
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "build" / "rephrase" / "manual"
OUT = ROOT / "data" / "rephrased.json"
KEYS = "ABCDEF"


def norm(s):
    s = s.strip().casefold().rstrip(".!?")
    return re.sub(r"\s+", " ", s)


def check(q, entry, sibling_questions):
    """Return a list of problems with one hand-written entry (empty = OK)."""
    problems = []
    if not isinstance(entry, list) or len(entry) < 4:
        return ["entry is not [q_da, q_en, [c_da, c_en], [w_da, w_en], ...]"]
    q_da, q_en, *choices = entry
    if not (isinstance(q_da, str) and q_da.strip() and isinstance(q_en, str) and q_en.strip()):
        problems.append("empty question text")
    if len(choices) != len(q["options"]):
        problems.append(f"{len(choices)} choices, original has {len(q['options'])}")
    for c in choices:
        if not (isinstance(c, list) and len(c) == 2 and all(isinstance(t, str) and t.strip() for t in c)):
            problems.append(f"bad choice {c!r}")
            return problems
    das = [norm(c[0]) for c in choices]
    ens = [norm(c[1]) for c in choices]
    if len(set(das)) != len(das):
        problems.append("duplicate Danish choices")
    if len(set(ens)) != len(ens):
        problems.append("duplicate English choices")
    if norm(q_da) == norm(q["question_da"]):
        problems.append("question_da is unchanged from the original")
    if norm(q_da) in sibling_questions:
        problems.append("question_da copies another exam phrasing of the same fact")
    for da, en in choices:
        if not da.rstrip().endswith((".", "?", "!")):
            problems.append(f"Danish choice without final full stop: {da!r}")
        if en.rstrip().endswith("."):
            problems.append(f"English choice ends with a full stop: {en!r}")
        if len(da) > 120:
            problems.append(f"choice too long: {da!r}")
    longest_wrong = max(len(c[0]) for c in choices[1:])
    if len(choices[0][0]) > 1.8 * longest_wrong + 10:
        problems.append("correct choice is much longer than the wrong ones (giveaway)")
    if not 0.3 <= len(q_da) / max(1, len(q["question_da"])) <= 3.0:
        problems.append("question length far from the original")
    # ja/nej: the two choices must not both say Ja or both say Nej
    orig = {norm(o["text_da"]) for o in q["options"]}
    if orig == {"ja", "nej"}:
        first = [norm(c[0]).split(",")[0].split()[0] for c in choices]
        if sorted(first) != ["ja", "nej"]:
            problems.append(f"ja/nej choices do not start with one Ja and one Nej: {first}")
    return problems


def main():
    questions = json.loads((ROOT / "data" / "questions.json").read_text(encoding="utf-8"))
    clusters = {c["id"]: c for c in json.loads((ROOT / "data" / "clusters.json").read_text(encoding="utf-8"))}
    by_id = {q["id"]: q for q in questions}
    src = {}
    for path in sorted(SRC.glob("b*.json")):
        for qid, entry in json.loads(path.read_text(encoding="utf-8")).items():
            if qid in src:
                sys.exit(f"{path.name}: {qid} appears twice")
            src[qid] = entry
    unknown = sorted(set(src) - set(by_id))
    if unknown:
        sys.exit(f"unknown question ids: {unknown}")

    items, dropped = {}, {}
    for q in questions:  # questions.json order
        entry = src.get(q["id"])
        if entry is None:
            continue
        cl = clusters.get(q["cluster_id"], {})
        siblings = {norm(v["question_da"]) for v in cl.get("variants", [])}
        siblings |= {norm(by_id[i]["question_da"]) for i in cl.get("question_ids", []) if i in by_id}
        problems = check(q, entry, siblings)
        if problems:
            dropped[q["id"]] = problems
            continue
        q_da, q_en, *choices = entry
        orig_wrong = {norm(o["text_da"]) for o in q["options"] if o["key"] not in q["correct"]}
        opts = []
        for i, (da, en) in enumerate(choices):
            if i == 0:
                origin = "reworded_correct"
            else:
                origin = "reworded_wrong" if norm(da) in orig_wrong else "new_wrong"
            opts.append({"text_da": da.strip(), "text_en": en.strip(), "origin": origin, "_ok": i == 0})
        vid = f"{q['id']}~1"
        random.Random(vid).shuffle(opts)
        correct = []
        for key, o in zip(KEYS, opts):
            o["key"] = key
            if o.pop("_ok"):
                correct.append(key)
        variant = {
            "vid": vid,
            "question_da": q_da.strip(),
            "question_en": q_en.strip(),
            "options": [{"key": o["key"], "text_da": o["text_da"], "text_en": o["text_en"], "origin": o["origin"]}
                        for o in opts],
            "correct": correct,
        }
        assert len(correct) == 1 and len(variant["options"]) == len(q["options"])
        items[q["id"]] = [variant]

    meta = {
        "model": "claude-opus-5-5 (written in a Claude Code session, reviewed by hand)",
        "prompt_version": 1,
        "generated": datetime.date.today().isoformat(),
        "questions_total": len(questions),
        "questions_with_variants": len(items),
        "variants_total": sum(len(v) for v in items.values()),
    }
    OUT.write_text(json.dumps({"meta": meta, "items": items}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(items)} of {len(questions)} questions have a variant")
    missing = [q["id"] for q in questions if q["id"] not in src]
    if missing:
        print(f"no variant written for {len(missing)}: {missing[:10]}")
    for qid, problems in dropped.items():
        print(f"DROPPED {qid}: {'; '.join(problems)}")
    same_letter = sum(1 for q in questions if q["id"] in items and items[q["id"]][0]["correct"] == q["correct"])
    print(f"correct letter unchanged from the original in {same_letter} of {len(items)}")


if __name__ == "__main__":
    main()
