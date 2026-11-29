const ITEMS = [
  { id: "home", href: "#/", icon: "🏠", label: "Home" },
  { id: "visitors", href: "#/visitors", icon: "👥", label: "Visitors" },
  { id: "notifications", href: "#/notifications", icon: "🔔", label: "Notifications" },
];

export default function Nav({ current, health }) {
  const ok = health.data?.status === "healthy";
  const state = health.loading && !health.data && !health.error ? "pending" : ok ? "ok" : "down";
  const title =
    state === "ok"
      ? `Backend online · InfluxDB connected · Pi: ${health.data.pi_image_server}`
      : state === "pending"
      ? "Checking backend…"
      : `Backend offline: ${health.error?.message ?? "unknown error"}`;

  return (
    <nav className="app-nav">
      {ITEMS.map((item) => (
        <a
          key={item.id}
          href={item.href}
          className={`nav-item${current === item.id ? " is-active" : ""}`}
          aria-current={current === item.id ? "page" : undefined}
        >
          <span className="nav-ico" aria-hidden="true">{item.icon}</span>
          <span className="nav-txt">{item.label}</span>
        </a>
      ))}
      <span className={`status-pill status-pill--${state}`} title={title}>
        <span className="status-dot" aria-hidden="true" />
        <span className="status-txt">
          {state === "ok" ? "Online" : state === "pending" ? "Connecting" : "Offline"}
        </span>
      </span>
    </nav>
  );
}
