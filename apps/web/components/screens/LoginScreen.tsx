"use client";

import { useState } from "react";

interface LoginScreenProps {
  onLogin: (email: string, password: string) => Promise<void>;
}

export function LoginScreen({ onLogin }: LoginScreenProps) {
  const [email, setEmail] = useState("admin@stakes.example.com");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [isLoading, setIsLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setIsLoading(true);

    try {
      if (!email || !password) {
        setError("Email and password are required.");
        return;
      }

      await onLogin(email, password);
    } catch (loginError) {
      setError(
        loginError instanceof Error
          ? loginError.message
          : "Unable to sign in.",
      );
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="login-shell">
      <div className="app-shell">
        <div className="login-surface">
          <header>
            <div className="eyebrow" style={{ textAlign: "center" }}>
              Internal Platform
            </div>
            <h1>Stakes</h1>
            <p>
              Stock/cash strategy decision platform. Sign in to access your
              account context.
            </p>
          </header>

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

            <button type="submit" disabled={isLoading}>
              {isLoading ? "Signing in..." : "Sign in"}
            </button>
          </form>

          <div style={{ textAlign: "center" }}>
            <p className="body-copy" style={{ fontSize: "12px" }}>
              Uses Supabase Auth when configured; otherwise loads the local API
              profile for development.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
