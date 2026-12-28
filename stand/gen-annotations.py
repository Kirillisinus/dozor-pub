import re, json, sys
src = open("lab.clab.yml", encoding="utf-8").read()
nodes = {}; cur = None
for line in src.splitlines():
    m = re.match(r"^    ([^ #][^:]*):\s*$", line)
    if m: cur = m.group(1); nodes[cur] = {}; continue
    if cur:
        m = re.match(r"^        graph-(level|group|icon): (.*)$", line)
        if m: nodes[cur][m.group(1)] = m.group(2).strip('"')
nodes = {k: v for k, v in nodes.items() if "level" in v}
links = re.findall(r'endpoints: \["([^:"]+):[^"]*", "([^:"]+):', src)
kids = {n: [] for n in nodes}
for a, b in links:
    if a in nodes and b in nodes and int(nodes[b]["level"]) == int(nodes[a]["level"]) + 1:
        kids[a].append(b)
step = 100; pos = {}
leaves = [n for n in nodes if nodes[n]["level"] == "4"]
for i, n in enumerate(leaves): pos[n] = i * step
def xc(n):
    if n in pos: return pos[n]
    ks = [xc(k) for k in kids[n]]
    pos[n] = sum(ks) / len(ks) if ks else 0
    return pos[n]
for n in nodes: xc(n)
# dist2 / acc2 резерв не влияет на раскладку
iconmap = {"switch": "switch", "server": "server", "client": "pc"}
out = {"freeTextAnnotations": [], "freeShapeAnnotations": [], "trafficRateAnnotations": [],
       "scriptButtonAnnotations": [], "groupStyleAnnotations": [],
       "networkNodeAnnotations": [{"id": "host:mon0", "type": "host", "label": "host:mon0",
                                    "position": {"x": int(pos["core1"]) + 200, "y": 0}}],
       "nodeAnnotations": []}
for n, a in nodes.items():
    out["nodeAnnotations"].append({"id": n, "icon": iconmap[a["icon"]], "group": a["group"],
        "level": a["level"], "position": {"x": int(pos[n]), "y": (int(a["level"]) - 1) * 200}})
out["edgeAnnotations"] = []; out["viewerSettings"] = {}
json.dump(out, open("lab.clab.yml.annotations.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
open("lab.clab.yml.annotations.json", "a").write("\n")
print(len(out["nodeAnnotations"]), "узлов")
