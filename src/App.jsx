import { Suspense, lazy } from 'react';
import { PlannerProvider } from './context/PlannerContext.jsx';
import { RouterProvider, match, useRouter } from './lib/router.jsx';
import Navbar from './components/layout/Navbar.jsx';
import Footer from './components/layout/Footer.jsx';
import Toaster from './components/ui/Toaster.jsx';
import Home from './pages/Home.jsx';
import NotFound from './pages/NotFound.jsx';

// Pages other than the home page load on demand, so the first visit downloads less.
const Plan = lazy(() => import('./pages/Plan.jsx'));
const GroupPlan = lazy(() => import('./pages/GroupPlan.jsx'));
const Trips = lazy(() => import('./pages/Trips.jsx'));
const Destination = lazy(() => import('./pages/Destination.jsx'));
const Admin = lazy(() => import('./pages/Admin.jsx'));
const TravelTwin = lazy(() => import('./pages/TravelTwin.jsx'));
const AgentControl = lazy(() => import('./pages/AgentControl.jsx'));
const Guardian = lazy(() => import('./pages/Guardian.jsx'));
const TripHub = lazy(() => import('./pages/TripHub.jsx'));
const GroupRoom = lazy(() => import('./pages/GroupRoom.jsx'));
const Decided = lazy(() => import('./pages/Decided.jsx'));
const Explore = lazy(() => import('./pages/Explore.jsx'));
const SharedTrip = lazy(() => import('./pages/SharedTrip.jsx'));

function Loading() {
  return (
    <main id="main" className="mx-auto mt-16 min-h-[70vh] max-w-page px-4 py-16 sm:px-6">
      <p className="text-ink-600" role="status">Loading…</p>
    </main>
  );
}

function Page() {
  const { path } = useRouter();
  if (path === '/') return <Home />;
  if (path === '/plan') return <Plan />;
  if (path === '/group') return <GroupPlan />;
  if (path === '/trips') return <Trips />;
  if (path === '/admin') return <Admin />;
  if (path === '/twin') return <TravelTwin />;
  if (path === '/agents') return <AgentControl />;
  if (path === '/guardian') return <Guardian />;
  if (path === '/decided') return <Decided />;
  if (path === '/explore') return <Explore />;
  const dest = match('/destinations/:id', path);
  if (dest) return <Destination id={dest.id} />;
  const trip = match('/trip/:id', path);
  if (trip) return <TripHub id={trip.id} />;
  const group = match('/g/:code', path);
  if (group) return <GroupRoom key={group.code} code={group.code} />;   // a new code is a new room
  const shared = match('/s/:token', path);
  if (shared) return <SharedTrip key={shared.token} share={shared.token} />;
  return <NotFound />;
}

function Layout() {
  const { path } = useRouter();
  return (
    <>
      <Navbar />
      <Suspense fallback={<Loading />}>
        <Page />
      </Suspense>
      {path !== '/plan' && !path.startsWith('/trip/') && <Footer />}
      <Toaster />
    </>
  );
}

export default function App() {
  return (
    <RouterProvider>
      <PlannerProvider>
        <Layout />
      </PlannerProvider>
    </RouterProvider>
  );
}
