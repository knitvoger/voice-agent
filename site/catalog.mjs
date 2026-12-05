export function validateCatalog(catalog) {
  if (!Array.isArray(catalog) || catalog.length === 0) throw new Error("The demo catalog must be a nonempty array.");
  const ids = new Set();
  for (const demo of catalog) {
    if (!demo || typeof demo !== "object") throw new Error("Each demo must be an object.");
    if (typeof demo.id !== "string" || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(demo.id) || ids.has(demo.id)) {
      throw new Error(`Invalid or duplicate demo id: ${demo.id}`);
    }
    ids.add(demo.id);
    for (const field of ["title", "category", "description", "note"]) {
      if (typeof demo[field] !== "string" || !demo[field].trim()) throw new Error(`Missing ${field} for ${demo.id}.`);
    }
    if (!["ready", "coming-soon"].includes(demo.status)) throw new Error(`Invalid status for ${demo.id}.`);
    if (demo.status === "ready") {
      if (typeof demo.href !== "string" || !/^\.\/(?:cost-lab|demos\/[a-z0-9]+(?:-[a-z0-9]+)*)\/$/.test(demo.href)) {
        throw new Error(`Demo ${demo.id} must link to a local demo directory or Cost Lab.`);
      }
      if (typeof demo.action !== "string" || !demo.action.trim()) throw new Error(`Missing action for ${demo.id}.`);
    } else if (demo.href !== undefined || demo.action !== undefined) {
      throw new Error(`Coming-soon demo ${demo.id} must not have a link or action.`);
    }
  }
  return catalog;
}
