import { Link } from "react-router";
export function Logo({ to = "/" }: { to?: string }) {
  return (
    <Link to={to} className="wordmark" aria-label="IT Match — на главную">
      <span className="wordmark-symbol" aria-hidden><span /><span /></span>
      <span>IT Match</span>
    </Link>
  );
}
