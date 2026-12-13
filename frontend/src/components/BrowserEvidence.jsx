import { useEffect, useState } from "react";
import { imageBlob } from "../api.js";

export default function BrowserEvidence({ path }) {
  const [url, setUrl] = useState(""),
    [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let objectUrl;
    imageBlob(path, controller.signal)
      .then((blob) => {
        if (!controller.signal.aborted) {
          objectUrl = URL.createObjectURL(blob);
          setUrl(objectUrl);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err.message);
      });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path]);
  return error ? (
    <p className="auth-error" role="alert">
      {error}
    </p>
  ) : url ? (
    <img
      className="browser-evidence"
      src={url}
      alt="Application form filled and verified by the browser agent"
    />
  ) : (
    <p className="evidence-loading">Loading browser evidence…</p>
  );
}
