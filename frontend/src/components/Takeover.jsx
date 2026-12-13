import { useEffect, useRef, useState } from "react";
import { api, imageBlob } from "../api.js";

const KEYS = ["Enter", "Tab", "Backspace", "Escape"];

export default function Takeover({ runId, reason }) {
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const current = useRef("");
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const blob = await imageBlob(
          `/api/runs/${runId}/takeover/frame`,
          controller.signal,
        );
        const next = URL.createObjectURL(blob);
        if (current.current) URL.revokeObjectURL(current.current);
        current.current = next;
        setUrl(next);
      } catch {
        // No frame yet; the next poll will try again.
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 800);
    }
    poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
      if (current.current) URL.revokeObjectURL(current.current);
      current.current = "";
    };
  }, [runId]);
  async function send(input) {
    setError("");
    try {
      await api(`/api/runs/${runId}/takeover/input`, input);
    } catch (err) {
      setError(err.message);
    }
  }
  function click(event) {
    const box = event.currentTarget.getBoundingClientRect();
    send({
      type: "click",
      x: (event.clientX - box.left) / box.width,
      y: (event.clientY - box.top) / box.height,
    });
  }
  return (
    <div className="input-request takeover">
      <div className="section-label">Your turn</div>
      <p>
        {reason === "email_code"
          ? "The employer emailed you a security code. Click the code box below, type it, and press Enter."
          : "The site wants to check that a person is here. Complete the check in the live view below."}
      </p>
      {url ? (
        <img
          className="takeover-view"
          src={url}
          alt="Live view of the application form. Click to interact."
          onClick={click}
        />
      ) : (
        <p className="evidence-loading">Connecting to the browser…</p>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (text) send({ type: "text", text });
          setText("");
        }}
      >
        <label>
          Type into the selected box
          <input value={text} onChange={(event) => setText(event.target.value)} />
        </label>
        <div className="actions">
          <button className="primary">Type</button>
          {KEYS.map((key) => (
            <button
              key={key}
              type="button"
              className="secondary"
              onClick={() => send({ type: "key", key })}
            >
              {key}
            </button>
          ))}
          <button type="button" className="secondary" onClick={() => send({ type: "scroll", dy: -400 })}>
            Scroll up
          </button>
          <button type="button" className="secondary" onClick={() => send({ type: "scroll", dy: 400 })}>
            Scroll down
          </button>
        </div>
      </form>
      {error && (
        <p className="auth-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
