import { BadgeCheck, EyeOff, Link2, Scale, UsersRound } from "lucide-react";
import type { ReactNode } from "react";
import { Logo } from "../../ui/Logo";

type Audience = "candidate" | "employer";

/** Обещание сервиса — своё для каждой стороны: кандидату и работодателю важно разное. */
const PITCH: Record<Audience, { title: [string, string]; points: { icon: typeof Scale; text: string }[] }> = {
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
};

type Props = { title: string; subtitle?: ReactNode; children: ReactNode; audience?: Audience };

/** Общая разметка страниц входа, регистрации и операций по почте. */
export function AuthLayout({ title, subtitle, children, audience = "candidate" }: Props) {
  const pitch = PITCH[audience];
  return (
    <div className="min-h-dvh px-4 sm:px-6">
      <header className="mx-auto flex h-[4.25rem] max-w-6xl items-center border-b border-line">
        <Logo />
      </header>

      <main className="mx-auto grid max-w-6xl items-start gap-12 py-8 sm:py-16 lg:grid-cols-[minmax(0,27rem)_minmax(0,1fr)] lg:gap-20">
        <div className="mx-auto w-full max-w-md rounded-xl border border-line bg-surface p-5 sm:p-8">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">{title}</h1>
          {subtitle && <p className="mt-2 text-sm text-muted">{subtitle}</p>}
          <div className="mt-7">{children}</div>
        </div>
        <aside className="hidden min-w-0 lg:block lg:py-6">
          <h2 className="max-w-xl text-4xl font-semibold leading-tight tracking-tight">
            {pitch.title.join(" ")}
          </h2>
          <ul className="mt-7 grid divide-y divide-line border-y border-line">
            {pitch.points.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-center gap-3 py-3.5 text-muted">
                <Icon className="size-5 shrink-0 text-info" aria-hidden />
                {text}
              </li>
            ))}
          </ul>
        </aside>
      </main>
    </div>
  );
}
