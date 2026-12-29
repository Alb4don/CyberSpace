export class RequestFailed extends Error {}

async function failure(response) {
  let body = {};
  try {
    body = await response.json();
  } catch {
    body = {};
  }
  const message = typeof body.message === "string" ? body.message : "The server did not accept the request.";
  return new RequestFailed(body.reference ? `${message} Reference ${body.reference}.` : message);
}

export async function fetchJson(path) {
  const response = await fetch(path, { credentials: "omit" });
  if (!response.ok) throw await failure(response);
  return response.json();
}

export async function* simulate(settings, signal) {
  const response = await fetch("/api/simulations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "omit",
    body: JSON.stringify(settings),
    signal,
  });
  if (!response.ok) throw await failure(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    for (const line of lines) {
      const event = JSON.parse(line);
      if (event.type === "error") {
        throw new RequestFailed(event.reference ? `${event.message} Reference ${event.reference}.` : event.message);
      }
      finished = event.type === "complete";
      yield event;
    }
  }
  if (!finished) throw new RequestFailed("The connection closed before the run finished. Start it again.");
}
