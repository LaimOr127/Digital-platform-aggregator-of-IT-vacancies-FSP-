import { useEffect, useRef, useState } from "react";
import { Link, Navigate } from "react-router";
import { ApiError } from "../../api/errors";
import { externalApi, type ImportGrant } from "../../api/imports";
import type { MfaChallenge, UserRole } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { internalPortalNext, safeNext } from "../../auth/portal";
import { useScreenCopy } from "../../i18n/useScreenCopy";
import { withNext } from "../../lib/vacancyLink";
import { Alert } from "../../ui/Alert";
import { buttonClasses } from "../../ui/Button";
import { LoadingBlock } from "../../ui/Spinner";
import { AuthLayout } from "./AuthLayout";
import { MfaStep } from "./MfaStep";
import type { ExternalCallbackInput } from "./externalFlow";

type Outcome =
  | { kind: "continue"; next: string; state?: { importGrant: ImportGrant; actorId: string } | { externalDenied: true } }
  | { kind: "mfa"; challenge: MfaChallenge; next: string }
  | { kind: "unverified" | "failed" };

export default function ExternalCallback({ input }: { input: ExternalCallbackInput | null }) {
  const t = useScreenCopy();
  const { status, user, signIn } = useAuth();
  const request = useRef<Promise<Outcome> | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [mfaDestination, setMfaDestination] = useState<string | null>(null);

  useEffect(() => {
    if (status === "loading") return;
    let active = true;
    request.current ??= complete();
    void request.current.then((result) => { if (active) setOutcome(result); });
    return () => { active = false; };

    async function complete(): Promise<Outcome> {
      if (!input?.proof) return { kind: "failed" };
      const { proof, purpose } = input;
      input.proof = null;
      try {
        if (purpose === "login") {
          const { result, next } = await externalApi.completeLogin(proof);
          if ("mfa_token" in result) return { kind: "mfa", challenge: result, next };
          const signedIn = await signIn(result);
          return { kind: "continue", next: safeNext(next, signedIn.role) };
        }
        if (!user) return { kind: "failed" };
        if (purpose === "link") {
          const { next } = await externalApi.completeLink(proof);
          return { kind: "continue", next: safeNext(next, user.role) };
        }
        if (user.role !== "candidate") return { kind: "failed" };
        const { next, ...importGrant } = await externalApi.completeGrant(proof);
        return { kind: "continue", next: safeNext(next, user.role), state: { importGrant, actorId: user.id } };
      } catch (err) {
        if (err instanceof ApiError && err.code === "external_authorization_denied" && err.status === 403) {
          const next = internalPortalNext(err.context.next);
          if (next) return {
            kind: "continue",
            next: user ? safeNext(next, user.role) : withNext("/login", next),
            state: { externalDenied: true },
          };
        }
        return { kind: err instanceof ApiError && err.code === "email_not_verified" ? "unverified" : "failed" };
      }
    }
  }, [input, signIn, status, user]);

  if (mfaDestination) return <Navigate to={mfaDestination} replace />;
  if (outcome?.kind === "continue") return <Navigate to={outcome.next} state={outcome.state} replace />;
  const finishMfa = (role: UserRole) => {
    if (outcome?.kind === "mfa") setMfaDestination(safeNext(outcome.next, role));
  };
  return (
    <AuthLayout title={t("Внешняя авторизация")}>
      {!outcome && <LoadingBlock />}
      {outcome?.kind === "mfa" && (
        <MfaStep challenge={outcome.challenge}
          onRestart={() => setMfaDestination(withNext("/login", internalPortalNext(outcome.next)))}
          onSignedIn={(me) => finishMfa(me.role)} />
      )}
      {(outcome?.kind === "failed" || outcome?.kind === "unverified") && (
        <div className="grid gap-4">
          <Alert>{t(outcome.kind === "unverified" ? "Для входа подтвердите почту своего аккаунта." : "Не удалось подтвердить внешнюю авторизацию. Начните её заново.")}</Alert>
          <Link className={buttonClasses("secondary")} to={user ? safeNext(null, user.role) : "/login"}>
            {t(user ? "В кабинет" : "Войти")}
          </Link>
        </div>
      )}
    </AuthLayout>
  );
}
