import { eventStream, fingerprint, sharedStream, type SharedStream } from "@amy-workspaice/suite/live";
import { getApiKey, type Api, type ChangeEvent } from "./api";

const streams = new WeakMap<Api, SharedStream<ChangeEvent>>();
const LIST_EVENTS = new Set(["created", "changed", "deleted"]);

/**
 * Follow change events for one workbook, or for the workbook list with `null`. Every page and
 * tab shares one stream of all changes (see @amy-workspaice/suite/live) and each follower picks
 * out its own, so open tabs never use up the browser's six connections to Sheets.
 */
export function follow(api: Api, workbook: string | null, onEvent: (e: ChangeEvent) => void): () => void {
  let stream = streams.get(api);
  if (!stream) {
    stream = sharedStream<ChangeEvent>(
      `sheets:${fingerprint(getApiKey())}`,
      eventStream((signal) => api.raw("/api/events", { signal })),
    );
    streams.set(api, stream);
  }
  return stream.subscribe((e) => {
    if (workbook ? e.workbook === workbook : LIST_EVENTS.has(e.type)) onEvent(e);
  });
}
