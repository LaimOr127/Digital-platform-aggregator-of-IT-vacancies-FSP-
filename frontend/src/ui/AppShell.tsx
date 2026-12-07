// Оболочка кабинетов: шапка с разделом, пользователем и выходом; контент с плавным появлением.
import { LogOut } from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { errorMessage } from "../api/errors";
import { useAuth } from "../auth/AuthProvider";
import { PORTALS } from "../auth/portal";
import { FirstSteps } from "../features/onboarding/FirstSteps";
import { Button } from "./Button";
import { Logo } from "./Logo";
import { useToast } from "./Toast";

export type NavItem = {
  to: string;
  label: string;
  end?: boolean;
  /** что-то новое в разделе (как непрочитанное сообщение) */
  dot?: boolean;
  /** подразделы: показываются второй строкой, пока раздел открыт */
  children?: NavItem[];
};

const isActive = (item: NavItem, pathname: string): boolean =>
  item.children
    ? item.children.some((child) => isActive(child, pathname))
    : item.end
      ? pathname === item.to
      : pathname === item.to || pathname.startsWith(`${item.to}/`);

const hasDot = (item: NavItem): boolean => Boolean(item.dot || item.children?.some(hasDot));

export function AppShell({ children, actions, nav }: { children: ReactNode; actions?: ReactNode; nav?: NavItem[] }) {
  const auth = useAuth();
  const reduceMotion = useReducedMotion();
  const notify = useToast();
  const user = auth.status === "authenticated" ? auth.user : null;
  const { pathname } = useLocation();
  const group = nav?.find((item) => item.children && isActive(item, pathname));

  const [leaving, setLeaving] = useState(false);
  // выход подтверждает сервер; после выхода защита маршрута сама уведёт на главную
  const signOut = async () => {
    setLeaving(true);
    try {
      await auth.signOut();
    } catch (err) {
      notify(`Не удалось выйти: ${errorMessage(err)}`, "error");
      setLeaving(false);
    }
  };

  return (
    <div className="min-h-dvh">
      <header className="app-header sticky top-0 z-30 border-b border-line/40 bg-bg/90 backdrop-blur-xl">
        <div className="mx-auto flex min-h-16 max-w-6xl items-center gap-4 px-4 sm:px-6">
          <Logo to={user ? PORTALS[user.role].path : "/"} />
          {user && <span className="hidden text-sm text-muted sm:inline">/ {PORTALS[user.role].title}</span>}
          <div className="ml-auto flex items-center gap-2">
            {actions}
            {user && <span className="hidden max-w-48 truncate text-sm text-muted md:inline">{user.email}</span>}
            <Button variant="ghost" size="sm" onClick={signOut} loading={leaving} aria-label="Выйти">
              <LogOut className="size-4" aria-hidden />
              <span className="hidden sm:inline">Выйти</span>
            </Button>
          </div>
        </div>
        {nav && (
          <nav aria-label="Разделы кабинета" className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-4 pb-3 sm:px-6">
            {nav.map((item) => (
              <TabLink key={item.to} item={item} active={isActive(item, pathname)} />
            ))}
          </nav>
        )}
        {group?.children && (
          <nav
            aria-label={`Подразделы: ${group.label}`}
            className="mx-auto flex max-w-6xl gap-1 overflow-x-auto px-4 py-1.5 sm:px-6"
          >
            {group.children.map((item) => (
              <SubTabLink key={item.to} item={item} active={isActive(item, pathname)} />
            ))}
          </nav>
        )}
      </header>
      <motion.main
        initial={reduceMotion ? false : { opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.25, ease: "easeOut" }}
        className="mx-auto max-w-6xl px-4 py-8 sm:px-6"
      >
        {user && user.role !== "admin" && <FirstSteps key={user.id} role={user.role} />}
        {children}
      </motion.main>
    </div>
  );
}

function Dot({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <>
      <span className="ml-1.5 inline-block size-2 rounded-full bg-accent align-middle" aria-hidden />
      <span className="sr-only">, есть новое</span>
    </>
  );
}

function TabLink({ item, active }: { item: NavItem; active: boolean }) {
  return (
    <Link
      to={item.to}
      aria-current={active ? "page" : undefined}
      className={`inline-flex min-h-11 items-center whitespace-nowrap rounded-full px-4 text-sm font-medium transition-colors focus-visible:outline-offset-[-4px] ${
        active ? "bg-surface-2 text-fg" : "text-muted hover:bg-surface hover:text-fg"
      }`}
    >
      {item.label}
      <Dot show={hasDot(item)} />
    </Link>
  );
}

function SubTabLink({ item, active }: { item: NavItem; active: boolean }) {
  return (
    <Link
      to={item.to}
      aria-current={active ? "page" : undefined}
      className={`inline-flex min-h-11 items-center whitespace-nowrap rounded-lg px-3 text-sm transition-colors focus-visible:outline-offset-[-4px] sm:min-h-9 ${
        active ? "bg-surface-2 text-fg" : "text-muted hover:text-fg"
      }`}
    >
      {item.label}
      <Dot show={hasDot(item)} />
    </Link>
  );
}

export function PageHeader({ title, text, children }: { title: string; text?: string; children?: ReactNode }) {
  return (
    <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>
        {text && <p className="mt-1.5 max-w-2xl text-sm text-muted">{text}</p>}
      </div>
      {children}
    </div>
  );
}
