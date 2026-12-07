import { useScreenCopy } from "../../i18n/useScreenCopy";
import { useState } from "react";
import { Link, Navigate, useLocation, useSearchParams } from "react-router";
import { useAuth } from "../../auth/AuthProvider";
import { safeNext } from "../../auth/portal";
import { requestedVacancy, withNext } from "../../lib/vacancyLink";
import { FullScreenSpinner } from "../../ui/Spinner";
import { Alert } from "../../ui/Alert";
import { AuthLayout } from "./AuthLayout";
import { LoginForm } from "./LoginForm";
import { RegisterForm, type Role } from "./RegisterForm";

export default function AuthPage({ mode }: { mode: "login" | "register" }) {
  const t = useScreenCopy();
  const auth = useAuth();
  const [params] = useSearchParams();
  const { state } = useLocation();
  const next = params.get("next");
  const vacancy = requestedVacancy(next);
  const vacancyId = vacancy?.split("/").at(-1);
  const [role, setRole] = useState<Role>(params.get("role") === "employer" ? "employer" : "candidate");
  if (auth.status === "loading") return <FullScreenSpinner />;
  // единственная точка редиректа после входа: учитывает ?next= своего портала
  if (auth.status === "authenticated") return <Navigate to={safeNext(next, auth.user.role)} replace />;

  const login = mode === "login";
  return (
    <AuthLayout
      audience={role}
      title={login ? t("Вход") : t("Регистрация")}
      subtitle={
        <>
          {vacancy && <span className="mb-2 block">{t("Войдите как кандидат, чтобы открыть вакансию.")}</span>}
          {login ? t("Нет аккаунта?") + " " : t("Уже есть аккаунт?") + " "}
          <Link to={withNext(login ? "/register" : "/login", vacancy)} className="font-medium text-accent hover:underline">
            {login ? t("Зарегистрироваться") : t("Войти")}
          </Link>
        </>
      }
    >
      {login ? (
        <>
          {state?.externalDenied && <div className="mb-4"><Alert tone="warn">{t("Внешняя авторизация отменена.")}</Alert></div>}
          <LoginForm vacancyId={vacancyId} next={next} />
        </>
      ) : (
        <RegisterForm
          role={role}
          onRoleChange={setRole}
          vacancyId={role === "candidate" ? vacancyId : undefined}
        />
      )}
    </AuthLayout>
  );
}
