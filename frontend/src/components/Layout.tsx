import { useState } from 'react';
import { Link, NavLink, Outlet } from 'react-router';
import { DemoBanner } from './DemoBanner';

export function Layout() {
  const [open, setOpen] = useState(false);
  return (
    <div className="shell">
      <DemoBanner />
      <header className="topbar">
        <Link to="/" className="brand">Citeframe</Link>
        <button
          type="button"
          className="menu-toggle"
          aria-expanded={open}
          aria-controls="main-nav"
          onClick={() => setOpen(!open)}
        >
          Menu
        </button>
      </header>
      <div className="body">
        <nav id="main-nav" aria-label="Main" className={open ? 'open' : ''} onClick={() => setOpen(false)}>
          <NavLink to="/" end>Workspace</NavLink>
          <NavLink to="/findings">Findings</NavLink>
        </nav>
        <main><Outlet /></main>
      </div>
      <footer><Link to="/privacy">Privacy</Link></footer>
    </div>
  );
}
