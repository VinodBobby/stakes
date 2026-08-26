"use client";

import { useState } from "react";

interface LoginScreenProps {
  onLogin: (email: string, password: string) => Promise<void>;
  onCreateAccount: (email: string, password: string) => Promise<string | void>;
  onGoogleLogin: () => Promise<void>;
  isSupabaseConfigured: boolean;
  authError?: string;
}

type AuthMode = "sign-in" | "create-account";

export function LoginScreen({
  onLogin,
  onCreateAccount,
  onGoogleLogin,
  isSupabaseConfigured,
  authError = "",
}: LoginScreenProps) {
  const [mode, setMode] = useState<AuthMode>("sign-in");
  const [email, setEmail] = useState("admin@stakes.example.com");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [isGoogleLoading, setIsGoogleLoading] = useState(false);

  const isCreatingAccount = mode === "create-account";
  const displayedError = error || authError;

  const switchMode = (nextMode: AuthMode) => {
    setMode(nextMode);
    setError("");
    setNotice("");
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setNotice("");
    setIsLoading(true);

    try {
      if (!email || !password) {
        setError("Email and password are required.");
        return;
      }

      if (isCreatingAccount && password.length < 8) {
        setError("Password must be at least 8 characters.");
        return;
      }

      const message = isCreatingAccount
        ? await onCreateAccount(email, password)
        : await onLogin(email, password);
      if (message) {
        setNotice(message);
      }
    } catch (loginError) {
      setError(
        loginError instanceof Error
          ? loginError.message
          : `Unable to ${isCreatingAccount ? "create account" : "sign in"}.`,
      );
    } finally {
      setIsLoading(false);
    }
  };

  const handleGoogleLogin = async () => {
    setError("");
    setNotice("");
    setIsGoogleLoading(true);

    try {
      await onGoogleLogin();
    } catch (loginError) {
      setError(
        loginError instanceof Error
          ? loginError.message
          : "Unable to start Google sign in.",
      );
    } finally {
      setIsGoogleLoading(false);
    }
  };

  return (
    <div className="login-shell">
      <div className="app-shell">
        <div className="login-surface">
          <header>
            <div className="login-kicker">Internal Platform</div>
            <h1>Stakes</h1>
            <p>
              Stock/cash strategy decision platform. Sign in to access your
              account context.
            </p>
          </header>

          <div className="auth-mode-switch" aria-label="Authentication mode">
            <button
              className={mode === "sign-in" ? "is-active" : ""}
              onClick={() => switchMode("sign-in")}
              type="button"
            >
              Sign in
            </button>
            <button
              className={mode === "create-account" ? "is-active" : ""}
              onClick={() => switchMode("create-account")}
              type="button"
            >
              Create account
            </button>
          </div>

          <button
            className="oauth-button"
            disabled={!isSupabaseConfigured || isLoading || isGoogleLoading}
            onClick={handleGoogleLogin}
            type="button"
          >
            {isGoogleLoading ? "Opening Google..." : "Continue with Google"}
          </button>

          <div className="login-divider">
            <span>or</span>
          </div>

          <form className="login-form" onSubmit={handleSubmit}>
            <label>
              <span>Email</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="admin@stakes.example.com"
                autoComplete="email"
                disabled={isLoading}
              />
            </label>
            <label>
              <span>Password</span>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                autoComplete="current-password"
                disabled={isLoading}
              />
            </label>

            {displayedError && (
              <div className="login-error">{displayedError}</div>
            )}
            {notice && <div className="login-notice">{notice}</div>}

            <button type="submit" disabled={isLoading}>
              {isLoading
                ? isCreatingAccount
                  ? "Creating account..."
                  : "Signing in..."
                : isCreatingAccount
                  ? "Create account"
                  : "Sign in"}
            </button>
          </form>

          <div style={{ textAlign: "center" }}>
            <p className="body-copy text-meta">
              {isSupabaseConfigured
                ? "Google and email accounts use Supabase Auth."
                : "Supabase Auth is not configured in this environment."}
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
