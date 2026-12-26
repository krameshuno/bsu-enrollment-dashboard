// Live GPU list for the NRP GPU dashboard (https://checkavailgpus.web.app).
//
// NRP's public node list (the one behind https://nrp.ai/viz/resources/) can't be read from other websites,
// so this Worker reads it and returns the dashboard's data, in the same shape as the site's data.json.
// Answers are cached for 10 seconds at Cloudflare, so however many people have the page open, NRP is
// asked at most about once every 10 seconds per Cloudflare location. Free plan; no KV storage is used.
// The rules are a copy of nrp.py in krameshuno/nrp-gpu-dashboard; keep the two in step.

const RPC_URL = "https://portal.nrp.ai/rpc";
const FRESH_SECONDS = 10;
const BLOCKING = new Set(["NoSchedule", "NoExecute"]);
const RESERVATION = "nautilus.io/reservation";
const REBOOT = "nautilus.io/kured-node-reboot";
const MIN_CPU = 1;
const MIN_MEMORY = 2 * 1024 ** 3;
const SPECIAL = [
  ["MIG-1g.10gb", "nvidia.com/mig-small"], ["A100", "nvidia.com/a100"], ["H100", "nvidia.com/h100"],
  ["H200", "nvidia.com/h200"], ["GH200", "nvidia.com/gh200"], ["RTX-PRO-6000", "nvidia.com/rtx6000bw"],
  ["RTX-A6000", "nvidia.com/rtxa6000"], ["RTX-8000", "nvidia.com/rtx8000"], ["A40", "nvidia.com/a40"],
];
const QUOTA = new Set(["nvidia.com/a100", "nvidia.com/h100", "nvidia.com/h200", "nvidia.com/gh200"]);
const ORIGINS = ["https://checkavailgpus.web.app", "https://checkavailgpus.firebaseapp.com", "https://krameshuno.github.io"];

const number = v => { const n = parseFloat(v ?? 0); return Number.isFinite(n) ? Math.max(0, n) : 0; };
const cpuFree = node => number(node.CPUAvailableFloat ?? node.CPUAvailable);

function whyBlocked(node) {
  const taints = node.Taints || [];
  if (taints.some(t => t.key === RESERVATION)) return "reserved";
  if (node.IsUnschedulable || taints.some(t => BLOCKING.has(t.effect))) return "tainted";
  if (cpuFree(node) < MIN_CPU || number(node.MemoryAvailable) < MIN_MEMORY) return "full";
  return null;
}
function displayName(type) {
  let name = type.replace(/^NVIDIA-/, "").replace(/^GeForce-/, "").replaceAll("-", " ");
  return name.replace(/ Generation$/, "").replace("Workstation Edition", "").trim() || "Unknown type";
}
function resourceName(type) {
  for (const [text, resource] of SPECIAL) {
    const esc = text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (new RegExp(`(?<![A-Za-z0-9])${esc}(?![A-Za-z0-9])`).test(type)) return resource;
  }
  return "nvidia.com/gpu";
}
export function summarize(nodes) {
  const usable = [], skipped = { reserved: 0, tainted: 0, full: 0 };
  for (const node of nodes) {
    const free = Math.trunc(number(node.GPUAvailable));
    if (!free) continue;
    const reason = whyBlocked(node);
    if (reason) { skipped[reason] += free; continue; }
    const type = node.GPUType || "", resource = resourceName(type);
    usable.push({
      node: node.Name, gpu: displayName(type), product: type, resource, quota: QUOTA.has(resource),
      gpu_free: free, gpu_total: Math.trunc(number(node.GPUCapacity)), gpu_mem: number(node.GPUMem),
      cpu_free: Math.round(cpuFree(node) * 10) / 10, cpu_total: number(node.CPUCapacity),
      mem_free: number(node.MemoryAvailable), mem_total: number(node.MemoryCapacity),
      cuda: node.CUDA || "", region: node.Region || "",
      reboot: (node.Taints || []).some(t => t.key === REBOOT),
    });
  }
  usable.sort((a, b) => b.gpu_free - a.gpu_free || b.cpu_free - a.cpu_free || a.node.localeCompare(b.node));
  return { gpus_free: usable.reduce((s, n) => s + n.gpu_free, 0), nodes: usable, not_usable: skipped };
}

export default {
  async fetch(request, env, ctx) {
    const origin = request.headers.get("Origin") || "";
    const headers = { "Content-Type": "application/json", "Cache-Control": `public, max-age=${FRESH_SECONDS}`, Vary: "Origin" };
    if (ORIGINS.includes(origin)) headers["Access-Control-Allow-Origin"] = origin;
    const url = new URL(request.url);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: { ...headers, "Access-Control-Allow-Methods": "GET" } });
    if (url.pathname !== "/gpus" || request.method !== "GET") return new Response('{"error":"Try /gpus"}', { status: 404, headers });

    const cache = caches.default, key = new Request("https://gpus.cache/latest");
    let hit = await cache.match(key);
    if (!hit) {
      try {
        const r = await fetch(RPC_URL, { method: "POST", headers: { "Content-Type": "application/json" }, signal: AbortSignal.timeout(10000),
          body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "guest.ListNodeInfo", params: {} }) });
        if (!r.ok) throw new Error(`NRP answered ${r.status}`);
        const nodes = (await r.json())?.result?.Nodes;
        if (!nodes?.length) throw new Error("NRP sent an empty node list");
        const doc = { checked_at: new Date().toISOString().replace(/\.\d+Z$/, "Z"), live: true, ...summarize(nodes) };
        hit = new Response(JSON.stringify(doc), { headers: { "Content-Type": "application/json", "Cache-Control": `public, max-age=${FRESH_SECONDS}` } });
        ctx.waitUntil(cache.put(key, hit.clone()));
      } catch (e) {
        return new Response(JSON.stringify({ error: String(e.message || e) }), { status: 502, headers: { ...headers, "Cache-Control": "no-store" } });
      }
    }
    return new Response(hit.body, { headers });
  },
};
