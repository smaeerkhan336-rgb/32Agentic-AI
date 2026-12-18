#!/usr/bin/env python3
"""32-agent Ollama swarm. एक कमांड:  python swarm.py "आपका काम"
Only Python standard library needed. Ollama must be running."""
import json, os, re, sys, time, argparse, urllib.request, urllib.error
from agents import AGENTS, TIERS, system_prompt

HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
OUT = os.environ.get("SWARM_OUT", "swarm_out")
MAX_CTX = 6000  # chars of previous work passed on

def api(path, payload=None, timeout=1200):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(HOST + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def installed():
    try:
        return [m["name"] for m in api("/api/tags", timeout=10)["models"]]
    except Exception:
        sys.exit("Ollama नहीं चल रहा। पहले चलाइए:  ollama serve")

def pick_model(tier, have):
    for want in TIERS[tier]:
        for h in have:
            if h == want or h.split(":")[0] == want.split(":")[0] and h.endswith(want.split(":")[-1]):
                return h
    return have[0]  # कोई भी मौजूद मॉडल

def chat(model, system, user, as_json=False):
    p = {"model": model, "stream": False,
         "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
         "options": {"temperature": 0.2 if as_json else 0.5}}
    if as_json:
        p["format"] = "json"
    return api("/api/chat", p)["message"]["content"].strip()

def route(task, have, limit):
    catalog = "\n".join(f"- {k}: {v['role']}" for k, v in AGENTS.items()
                        if k not in ("router", "supervisor"))
    sysmsg = system_prompt("router")
    user = (f"Task: {task}\n\nAvailable agents:\n{catalog}\n\n"
            f'Return JSON only: {{"agents": ["id1","id2"], "why": "one line"}}. Max {limit} agents.')
    for _ in range(2):
        try:
            data = json.loads(chat(pick_model("fast", have), sysmsg, user, as_json=True))
            ids = [i for i in data.get("agents", []) if i in AGENTS and i not in ("router", "supervisor")]
            if ids:
                return ids[:limit], data.get("why", "")
        except Exception:
            pass
    return ["planner", "writer"], "router fallback"

def save_files(text, folder):
    n = 0
    for m in re.finditer(r"### FILE:\s*(.+?)\n(.*?)\n### END", text, re.S):
        rel = os.path.normpath(m.group(1).strip().strip("`"))
        if rel.startswith("..") or os.path.isabs(rel):  # सुरक्षा: बाहर नहीं लिखेगा
            continue
        path = os.path.join(folder, "files", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w", encoding="utf-8").write(m.group(2))
        n += 1
    return n

def run(task, forced=None, limit=6, review=True, quiet=False):
    have = installed()
    mem_path = os.path.join(OUT, "memory.md")
    memory = open(mem_path, encoding="utf-8").read()[-3000:] if os.path.exists(mem_path) else ""
    folder = os.path.join(OUT, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, exist_ok=True)

    if forced:
        ids, why = forced, "user chose"
    else:
        ids, why = route(task, have, limit)
    if review and "critic" not in ids and len(ids) > 1:
        ids.append("critic")
    print(f"\n▶ टीम: {' → '.join(ids)}\n  कारण: {why}\n")

    work = []
    for aid in ids:
        ag = AGENTS[aid]
        model = pick_model(ag["tier"], have)
        ctx = "\n\n".join(f"[{w[0]}]\n{w[1]}" for w in work)[-MAX_CTX:]
        user = f"TASK:\n{task}\n"
        if memory: user += f"\nTEAM MEMORY (old decisions):\n{memory}\n"
        if ctx: user += f"\nWORK SO FAR FROM OTHER AGENTS:\n{ctx}\n"
        user += f"\nNow do your part as {ag['name']}."
        t = time.time()
        print(f"  • {ag['name']:<18} [{model}] ...", end="", flush=True)
        try:
            out = chat(model, system_prompt(aid), user)
        except Exception as e:
            out = f"ERROR: {e}"
        print(f" {time.time()-t:.0f}s")
        work.append((aid, out))
        open(os.path.join(folder, f"{len(work):02d}_{aid}.md"), "w", encoding="utf-8").write(out)

    # Critic ने कमियाँ बताईं तो एक बार सुधार का मौका
    last = work[-1]
    if last[0] == "critic" and "APPROVED" not in last[1].upper() and len(work) > 1:
        fixer = work[-2][0]
        print(f"  ↻ {AGENTS[fixer]['name']} critic के सुझाव ठीक कर रहा है")
        user = f"TASK:\n{task}\n\nYOUR PREVIOUS WORK:\n{work[-2][1][-MAX_CTX:]}\n\nCRITIC FEEDBACK:\n{last[1]}\n\nReturn the full corrected work."
        try:
            fixed = chat(pick_model(AGENTS[fixer]["tier"], have), system_prompt(fixer), user)
            work.insert(-1, (fixer + "_fixed", fixed))
        except Exception:
            pass

    allwork = "\n\n".join(f"[{a}]\n{t}" for a, t in work)[-12000:]
    final = chat(pick_model("smart", have), system_prompt("supervisor"),
                 f"TASK:\n{task}\n\nALL AGENT OUTPUTS:\n{allwork}\n\nWrite the final answer for the user.")
    open(os.path.join(folder, "FINAL.md"), "w", encoding="utf-8").write(final)
    files = save_files(final, folder) or save_files(allwork, folder)

    try:  # याददाश्त
        note = chat(pick_model("fast", have), system_prompt("memory"),
                    f"TASK:\n{task}\n\nFINAL:\n{final[-4000:]}")
        open(mem_path, "a", encoding="utf-8").write(f"\n## {time.strftime('%Y-%m-%d %H:%M')} — {task[:80]}\n{note}\n")
    except Exception:
        pass

    print(f"\n{'='*60}\n{final}\n{'='*60}")
    print(f"📁 सब कुछ यहाँ सेव है: {folder}  (बनी फ़ाइलें: {files})")

def setup_cmds():
    print("# इन्हें एक बार चलाइए (छोटा सेट, ~16GB RAM तक चलेगा):")
    for m in ["llama3.2:3b", "qwen2.5-coder:7b", "qwen2.5:7b", "gemma2:9b"]:
        print(f"ollama pull {m}")
    print("\n# ज़्यादा RAM हो तो बेहतर:\nollama pull qwen2.5:14b")

def main():
    ap = argparse.ArgumentParser(description="32-agent Ollama swarm")
    ap.add_argument("task", nargs="*", help="आपका काम")
    ap.add_argument("--list", action="store_true", help="सभी 32 एजेंट दिखाओ")
    ap.add_argument("--setup", action="store_true", help="मॉडल डाउनलोड कमांड दिखाओ")
    ap.add_argument("--agents", help="खुद चुनें: backend,tester")
    ap.add_argument("--max", type=int, default=6, help="अधिकतम एजेंट (डिफ़ॉल्ट 6)")
    ap.add_argument("--no-review", action="store_true", help="critic छोड़ दो (तेज़)")
    a = ap.parse_args()
    if a.list:
        for k, v in AGENTS.items():
            print(f"{k:<12} {v['tier']:<6} {v['role']}")
        return
    if a.setup:
        return setup_cmds()
    task = " ".join(a.task).strip() or input("काम बताइए: ").strip()
    forced = [x.strip() for x in a.agents.split(",")] if a.agents else None
    if forced and any(x not in AGENTS for x in forced):
        sys.exit("गलत एजेंट id। देखें: python swarm.py --list")
    run(task, forced, a.max, not a.no_review)

if __name__ == "__main__":
    main()
