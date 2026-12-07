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
    <div className="grid min-h-dvh lg:grid-cols-2">
      <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-line bg-surface p-10 lg:flex">
        <div aria-hidden className="pointer-events-none absolute -bottom-40 -left-20 size-[32rem] rounded-full bg-accent/10 blur-3xl" />
        <Logo />
        <div className="relative">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight">
            {pitch.title[0]}
            <br />
            {pitch.title[1]}
          </h2>
          <ul className="mt-8 flex flex-col gap-4">
            {pitch.points.map(({ icon: Icon, text }) => (
              <li key={text} className="flex items-center gap-3 text-muted">
                <Icon className="size-5 shrink-0 text-accent" aria-hidden />
                {text}
              </li>
            ))}
          </ul>
        </div>
        <span aria-hidden />
      </aside>

      <main className="flex flex-col px-4 py-8 sm:px-10">
        <div className="lg:hidden">
          <Logo />
        </div>
        <div className="m-auto w-full max-w-md py-10">
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          {subtitle && <p className="mt-2 text-sm text-muted">{subtitle}</p>}
          <div className="mt-8">{children}</div>
        </div>
      </main>
    </div>
  );
}
