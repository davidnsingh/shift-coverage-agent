// Runs the agent off the main thread, so the page stays responsive while Python starts.
import { loadPyodide } from "./pyodide/pyodide.mjs";

async function start() {
  const [python, agent] = await Promise.all([loadPyodide(), fetch("agent.zip").then((r) => {
    if (!r.ok) throw new Error(`agent.zip: ${r.status}`);
    return r.arrayBuffer();
  })]);
  python.unpackArchive(agent, "zip");
  return python.pyimport("session");
}

const session = start();
session.then((s) => postMessage({ situations: JSON.parse(s.situations_json()) }), (e) => postMessage({ error: String(e) }));
onmessage = async ({ data }) => {
  try {
    postMessage({ id: data.id, view: JSON.parse((await session).play_json(JSON.stringify(data.request))) });
  } catch (e) {
    postMessage({ error: String(e) });
  }
};
