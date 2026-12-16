"use client";

import { useAuthz } from "@duar-auth/react";
import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { LoadingSpinner } from "@/components/ui/LoadingSpinner";
import { useLlmOnboardingGate } from "@/hooks/use-llm-onboarding-gate";
import { useTermsGate } from "@/hooks/use-terms";
import { usePreferencesSync } from "@/hooks/use-preferences-sync";

/** Runs hooks that require authentication context. */
function AuthenticatedShell({ children }: { children: ReactNode }) {
  usePreferencesSync();
  // Terms first: nobody should be asked for an API key before they have agreed.
  useTermsGate();
  useLlmOnboardingGate();
  return <>{children}</>;
}

/**
 * Route guard. Only bounces to /login when the session is truly gone
 * (`unauthenticated`). During `needs_reauth` — a valid authz token but the
 * memory-only IdP token lost on reload — we hold the spinner while the
 * AuthzProvider's `autoReauth` performs a silent (prompt=none) re-auth;
 * redirecting here would pre-empt it and cause the old reload-to-login bounce.
 *
 * `workspaceSlug` is the workspace in the URL. The session decides whose data the
 * API returns, so a page is never shown under another workspace's address.
 */
export function AuthGuardWrapper({
  children,
  workspaceSlug,
}: {
  children: ReactNode;
  workspaceSlug?: string;
}) {
  const { authState, isLoading, user } = useAuthz();
  const router = useRouter();
  const sessionSlug = user?.workspaceSlug;
  const otherWorkspace = Boolean(workspaceSlug && sessionSlug && workspaceSlug !== sessionSlug);

  useEffect(() => {
    if (!isLoading && authState === "unauthenticated") {
      router.replace("/login");
    }
  }, [isLoading, authState, router]);

  useEffect(() => {
    if (authState === "authenticated" && otherWorkspace) {
      router.replace(`/${sessionSlug}`);
    }
  }, [authState, otherWorkspace, sessionSlug, router]);

  if (isLoading || authState !== "authenticated" || otherWorkspace) {
    return (
      <LoadingSpinner
        size="lg"
        className="flex h-screen items-center justify-center bg-surface-sunken"
      />
    );
  }

  return <AuthenticatedShell>{children}</AuthenticatedShell>;
}
