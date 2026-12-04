import { type CopyStatus, useCopyToClipboard } from "@/hooks/useCopyToClipboard";

const COPY_LABELS: Record<CopyStatus, string> = {
  idle: "Copy",
  copied: "Copied",
  failed: "Select and copy the code below",
};

export function Code({ value }: { value: string }) {
  const { status, copy } = useCopyToClipboard();
  return (
    <div className="api-code">
      <pre>
        <code>{value}</code>
      </pre>
      <button onClick={() => void copy(value)} aria-live="polite">
        {COPY_LABELS[status]}
      </button>
    </div>
  );
}

export function Method() {
  return <span className="api-method">GET</span>;
}
