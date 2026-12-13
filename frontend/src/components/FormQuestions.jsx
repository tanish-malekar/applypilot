export default function FormQuestions({ pending, onResume, busy }) {
  function submit(event) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    onResume({
      answers: Object.fromEntries(
        pending.questions.map((q) => [
          q.id,
          q.kind === "checkboxes"
            ? data.getAll(q.id).join("\n")
            : String(data.get(q.id) ?? ""),
        ]),
      ),
    });
  }
  return (
    <div className="input-request">
      <div className="section-label">The form asks something new</div>
      <p>
        Answer once. These are saved to your profile memory and filled
        automatically next time. The application is sent when the form is
        complete.
      </p>
      <form onSubmit={submit}>
        {pending.questions.map((q) =>
          q.kind === "checkboxes" ? (
            <fieldset key={q.id}>
              <legend>{q.prompt}</legend>
              {q.options.map((option) => (
                <label key={option} className="checkbox-label">
                  <input type="checkbox" name={q.id} value={option} /> {option}
                </label>
              ))}
            </fieldset>
          ) : (
            <label key={q.id}>
              {q.prompt}
              {q.options.length ? (
                <select name={q.id} required defaultValue="">
                  <option value="" disabled>
                    Choose an answer
                  </option>
                  {q.options.map((option) => (
                    <option key={option}>{option}</option>
                  ))}
                </select>
              ) : q.kind === "textarea" ? (
                <textarea
                  name={q.id}
                  required
                  rows={5}
                  maxLength={4000}
                  defaultValue={q.suggestion}
                />
              ) : (
                <input name={q.id} required maxLength={4000} />
              )}
              {q.suggestion && <small>Drafted from your profile. Edit it before saving.</small>}
            </label>
          ),
        )}
        <button className="primary" disabled={busy}>
          Save answers & apply
        </button>
      </form>
    </div>
  );
}
