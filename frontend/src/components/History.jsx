const SECTIONS = {
  experience: {
    title: "Work experience",
    fields: [["title", "Title"], ["company", "Company"], ["dates", "Dates"]],
    blank: { title: "", company: "", dates: "", bullets: [] },
  },
  education: {
    title: "Education",
    fields: [["school", "School"], ["degree", "Degree"], ["dates", "Dates"]],
    blank: { school: "", degree: "", dates: "" },
  },
};

export default function History({ history, setHistory }) {
  return Object.entries(SECTIONS).map(([section, { title, fields, blank }]) => {
    const items = history[section];
    const update = (next) => setHistory({ ...history, [section]: next });
    const change = (index, key, value) =>
      update(items.map((item, i) => (i === index ? { ...item, [key]: value } : item)));
    return (
      <details className="advanced" key={section}>
        <summary>
          {title} ({items.length})
        </summary>
        {items.map((item, index) => (
          <div className="profile-fields history-entry" key={index}>
            {fields.map(([key, label]) => (
              <label key={key}>
                {label}
                <input value={item[key]} onChange={(event) => change(index, key, event.target.value)} />
              </label>
            ))}
            {section === "experience" && (
              <label className="wide">
                What you did · one per line
                <textarea
                  rows={4}
                  value={item.bullets.join("\n")}
                  onChange={(event) => change(index, "bullets", event.target.value.split("\n"))}
                />
              </label>
            )}
            <button type="button" className="text-button" onClick={() => update(items.filter((_, i) => i !== index))}>
              Remove
            </button>
          </div>
        ))}
        <button type="button" className="secondary" onClick={() => update([...items, blank])}>
          Add
        </button>
      </details>
    );
  });
}
