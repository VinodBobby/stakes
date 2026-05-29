"use client";

import { useRef, useState, type PointerEvent } from "react";

interface LoginScreenProps {
  onLogin: (email: string, password: string) => Promise<void>;
  onCreateAccount: (email: string, password: string) => Promise<string | void>;
  onGoogleLogin: () => Promise<void>;
  isSupabaseConfigured: boolean;
}

type AuthMode = "sign-in" | "create-account";

export function LoginScreen({
  onLogin,
  onCreateAccount,
  onGoogleLogin,
  isSupabaseConfigured,
}: LoginScreenProps) {
  const shellRef = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<AuthMode>("sign-in");
  const [email, setEmail] = useState("admin@stakes.example.com");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [isGoogleLoading, setIsGoogleLoading] = useState(false);

  const isCreatingAccount = mode === "create-account";

  const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const shell = shellRef.current;
    if (!shell) return;

    const rect = shell.getBoundingClientRect();
    shell.style.setProperty(
      "--login-mouse-x",
      `${event.clientX - rect.left}px`,
    );
    shell.style.setProperty("--login-mouse-y", `${event.clientY - rect.top}px`);
  };

  const handleSurfacePointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * 100;
    const y = ((event.clientY - rect.top) / rect.height) * 100;
    event.currentTarget.style.setProperty("--surface-mouse-x", `${x}%`);
    event.currentTarget.style.setProperty("--surface-mouse-y", `${y}%`);
  };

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
    <div
      className="login-shell"
      onPointerMove={handlePointerMove}
      ref={shellRef}
    >
      <div className="login-background" aria-hidden="true">
        <div className="login-grid" />
        <div className="login-cursor-glow" />
        <div className="login-cursor-ring" />
      </div>
      <div className="app-shell login-app-shell">
        <div className="login-surface" onPointerMove={handleSurfacePointerMove}>
          <header className="login-header">
            <div className="login-brand-mark">S</div>
            <div className="eyebrow">Internal Platform</div>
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

            {error && <div className="login-error">{error}</div>}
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
            <p className="body-copy" style={{ fontSize: "12px" }}>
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
