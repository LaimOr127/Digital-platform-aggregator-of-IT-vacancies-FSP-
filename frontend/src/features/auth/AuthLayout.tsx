import { BadgeCheck, EyeOff, Link2, Scale, UsersRound } from "lucide-react";
import type { ReactNode } from "react";
import { useScreenCopy } from "../../i18n/useScreenCopy";
import { LanguageSelect } from "../../i18n/LanguageSelect";
import { Logo } from "../../ui/Logo";

type Audience = "candidate" | "employer";

/** Обещание сервиса — своё для каждой стороны: кандидату и работодателю важно разное. */
const PITCH = {
  candidate: {
    title: ["Откликнитесь на вакансию", "и покажите свой уровень"],
    points: [
      { icon: BadgeCheck, text: "Грейд можно подтвердить тестом по своей специализации" },
      { icon: Scale, text: "Каждое предложение — с зарплатной вилкой" },
      { icon: EyeOff, text: "Контакты открываются только с вашего согласия" },
    ],
  },
  employer: {
    title: ["Проведите первичный отбор", "в одном кабинете"],
    points: [
      { icon: Link2, text: "Ссылка на вакансию для ваших кандидатов" },
      { icon: BadgeCheck, text: "Подтверждённый тестом грейд в откликах" },
      { icon: UsersRound, text: "Приглашения на собеседование из кабинета" },
    ],
  },
} as const satisfies Record<Audience, { title: readonly string[]; points: readonly { icon: typeof Scale; text: string }[] }>;

type Props = { title: string; subtitle?: ReactNode; children: ReactNode; audience?: Audience };

/** Общая разметка страниц входа, регистрации и операций по почте. */
export function AuthLayout({ title, subtitle, children, audience = "candidate" }: Props) {
  const t = useScreenCopy();
  const pitch = PITCH[audience];
  return (
    <div className="auth-page min-h-dvh px-4 sm:px-6">
      <header className="mx-auto flex h-[4.25rem] max-w-6xl items-center justify-between">
        <Logo />
        <LanguageSelect compact />
      </header>

      <main className="mx-auto grid max-w-6xl items-center gap-12 py-8 sm:py-20 lg:grid-cols-[minmax(0,27rem)_minmax(0,1fr)] lg:gap-20">
        <div className="mx-auto w-full max-w-md auth-panel rounded-[2rem] border border-line/40 bg-surface p-6 sm:p-10">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>
          {subtitle && <p className="mt-2 text-sm text-muted">{subtitle}</p>}
          <div className="mt-7">{children}</div>
        </div>
        <aside className="hidden min-w-0 lg:block lg:py-6">
          <h2 className="max-w-xl text-4xl font-semibold leading-tight tracking-tight">
            {pitch.title.map((part) => t(part)).join(" ")}
          </h2>
          <ul className="mt-8 grid gap-5">
            {pitch.points.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-center gap-4 text-muted">
                <Icon className="size-11 shrink-0 rounded-2xl bg-surface-2 p-3 text-info" aria-hidden />
                {t(text)}
              </li>
            ))}
          </ul>
        </aside>
      </main>
    </div>
  );
}
