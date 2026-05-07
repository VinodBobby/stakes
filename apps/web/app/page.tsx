import type { ProfileType } from "@stakes/contracts";

type Surface = {
  title: string;
  description: string;
};

const profileType: ProfileType = "admin";

const surfaces: Surface[] = [
  {
    title: "Platform Account Context",
    description:
      "Admins select an explicit account context. Regular users stay scoped to their assigned platform account."
  },
  {
    title: "Connected Financial Accounts",
    description:
      "Alpaca paper and live read-only accounts attach to a platform account and never expose raw credentials."
  },
  {
    title: "AI Strategy Foundry",
    description:
      "Prompts, generated strategy specs, risk memos, and review state are stored as auditable artifacts."
  },
  {
    title: "Backtesting Lab",
    description:
      "Backtests run in background workers using deterministic strategy code and account-scoped data."
  },
  {
    title: "Paper Deployment",
    description:
      "Approved strategy versions create order intents, pass risk checks, and submit only to Alpaca paper accounts."
  },
  {
    title: "Audit And Health",
    description:
      "Jobs, alerts, access failures, account switches, and execution events are visible from one operations view."
  }
];

export default function Home() {
  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">Stakes</div>
        <div className="context">
          Profile: {profileType} · Active account context required
        </div>
      </header>
      <main className="main">
        <section className="hero">
          <h1>Internal AI strategy operations</h1>
          <p>
            A monorepo foundation for account-scoped strategy research,
            deterministic backtesting, Alpaca paper deployment, and auditable
            internal workflows.
          </p>
        </section>

        <div className="status-row" aria-label="System assumptions">
          <span className="status-pill">Cloudflare edge</span>
          <span className="status-pill">Vercel web</span>
          <span className="status-pill">Docker API and worker</span>
          <span className="status-pill">Doppler secrets</span>
          <span className="status-pill warning">Live trading disabled</span>
        </div>

        <section className="grid" aria-label="MVP surfaces">
          {surfaces.map((surface) => (
            <article className="card" key={surface.title}>
              <h2>{surface.title}</h2>
              <p>{surface.description}</p>
            </article>
          ))}
        </section>
      </main>
    </div>
  );
}

