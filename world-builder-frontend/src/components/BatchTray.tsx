// The batch tray (spec 97 §Session API: a preview takes a batch; §Operation
// catalog: required companions).
//
// Some operations are refused unless a companion is in the same batch: a
// Pop bound to a custodian with the opening row its bank claim needs, the
// clone of a banked Pop, the last product of a vendor deleted together with
// the product that replaces it. An operation form previews exactly one
// operation, so "Add to batch" in the form queues the operation here instead,
// and "Preview batch (n)" previews the queued operations as one batch, in the
// order shown. Nothing is applied before the preview is confirmed.
//
// The tray holds no state: App.tsx owns the queue. It empties when the
// preview of the batch is confirmed and is kept when that preview is
// cancelled or refused. A companion fix the author accepts in that preview
// (spec 97 §Companion fixes) joins the queue at its end, so the tray stays
// the batch the preview shows.
//
// PROPS
//   operations  the queued operations, in batch order
//   busy        disables Preview while a request runs
//   onRemove    (index) => void   take one operation out
//   onClear     () => void        empty the tray
//   onPreview   () => void        preview the queue as one batch

import type { OperationCall } from "../lib/editorTypes";
import { formatValue } from "../lib/editorFormat";

export interface BatchTrayProps {
  operations: OperationCall[];
  busy?: boolean;
  onRemove: (index: number) => void;
  onClear: () => void;
  onPreview: () => void;
}

export function BatchTray({ operations, busy = false, onRemove, onClear, onPreview }: BatchTrayProps) {
  if (operations.length === 0) return null;
  return (
    <div
      className="wb-notice wb-banner wb-batch-tray"
      role="group"
      aria-label="Batch"
      data-testid="batch-tray"
      data-count={operations.length}
    >
      <strong>Batch</strong>
      <ol className="wb-batch-items">
        {operations.map((call, index) => (
          <li
            key={index}
            className="wb-batch-item"
            data-testid="batch-item"
            data-op={call.op}
            title={formatValue(call.args ?? {})}
          >
            <span className="wb-batch-op">
              {index + 1}. {call.op}
            </span>
            <button
              type="button"
              className="wb-link-btn"
              data-testid="batch-item-remove"
              aria-label={`Remove ${call.op} from the batch`}
              onClick={() => onRemove(index)}
            >
              remove
            </button>
          </li>
        ))}
      </ol>
      <button
        type="button"
        className="wb-btn-primary"
        data-testid="batch-preview"
        disabled={busy}
        onClick={onPreview}
      >
        Preview batch ({operations.length})
      </button>
      <button type="button" data-testid="batch-clear" onClick={onClear}>
        Clear
      </button>
      <span className="wb-muted">Previewed as one batch, in this order. Nothing changes until you confirm.</span>
    </div>
  );
}
