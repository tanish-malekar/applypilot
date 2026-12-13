import { ArrowLeft, Send } from "lucide-react";
export default function PrivacyPage({ navigate }) {
  return (
    <div className="privacy-page">
      <a
        className="brand"
        href="/"
        onClick={(event) => {
          event.preventDefault();
          navigate("/");
        }}
      >
        <span className="brand-mark">
          <Send size={20} />
        </span>
        ApplyPilot
      </a>
      <main>
        <button className="text-button" onClick={() => navigate("/")}>
          <ArrowLeft size={15} /> Back to home
        </button>
        <h1>Data & privacy</h1>
        <p className="privacy-intro">
          How your account and application information are used in ApplyPilot.
        </p>
        <section>
          <h2>Your account and workspace</h2>
          <p>
            Account sign-in is handled by Supabase. ApplyPilot uses your account
            ID, email, and available display name to open your workspace.
            Signing in with Google requests your basic identity and email; it
            does not request access to Gmail, Drive, or your contacts.
          </p>
          <p>
            Profile details you enter, missing facts you supply, application
            content, workflow history, submission receipts, and browser
            screenshots are stored for your account. Access to these records
            requires a valid session for that account. You can edit your profile
            from My profile.
          </p>
        </section>
        <section>
          <h2>Application preparation</h2>
          <p>
            To tailor your resume, read an uploaded resume, or answer form
            questions, ApplyPilot sends the relevant profile details and job
            description to Groq. Avoid adding information that you do not want
            processed for this purpose.
          </p>
          <p>
            Each account has its own browser profile, so cookies and site logins
            are kept apart from other users. Profiles, histories, and screenshots
            are stored on the application server and in Supabase PostgreSQL.
          </p>
        </section>
        <section>
          <h2>Optional workflow monitoring</h2>
          <p>
            When the maintainer enables LangSmith, it receives node names,
            status categories, and timings. Application text, identity,
            screenshots, credentials, and model prompts or responses are
            excluded from these traces. Monitoring has a fixed total usage cap.
          </p>
        </section>
        <section>
          <h2>Submissions</h2>
          <p>
            When you choose Apply on a live Greenhouse, Lever, or Ashby role and
            confirm, ApplyPilot submits your details and resume to that employer
            under your name. Sample roles stay in a sandbox and are never sent.
          </p>
        </section>
        <section>
          <h2>Questions about your data</h2>
          <p>
            ApplyPilot is maintained by{" "}
            <a
              href="https://github.com/tanish-malekar"
              target="_blank"
              rel="noopener noreferrer"
            >
              tanish-malekar
            </a>
            . Contact the maintainer through that profile for account or data
            questions.
          </p>
        </section>
      </main>
    </div>
  );
}
