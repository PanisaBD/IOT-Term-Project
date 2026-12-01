import { useHashRoute, usePolling } from "./hooks.js";
import { fetchHealth } from "./api.js";
import Nav from "./components/Nav.jsx";
import Home from "./pages/Home.jsx";
import Visitors from "./pages/Visitors.jsx";
import Activity from "./pages/Activity.jsx";

const PAGES = { home: Home, visitors: Visitors, activity: Activity };
// Old links (#/notifications) still open the Activity Log
const ALIASES = { notifications: "activity" };

export default function App() {
  const hashRoute = useHashRoute();
  const route = ALIASES[hashRoute] ?? hashRoute;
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
