import { useHashRoute, usePolling } from "./hooks.js";
import { fetchHealth } from "./api.js";
import Nav from "./components/Nav.jsx";
import Home from "./pages/Home.jsx";
import Visitors from "./pages/Visitors.jsx";
import Notifications from "./pages/Notifications.jsx";

const PAGES = { home: Home, visitors: Visitors, notifications: Notifications };

export default function App() {
  const route = useHashRoute();
  const health = usePolling(fetchHealth, 15000);
  const Page = PAGES[route] || Home;

  return (
    <>
      <Nav current={PAGES[route] ? route : "home"} health={health} />
      <main className="container">
        <Page key={route} />
      </main>
    </>
  );
}
