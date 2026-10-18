"use client";

import Script from "next/script";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { stakesApi } from "../../lib/api";
import { getSupabaseClient } from "../../lib/supabase";
import {
  NotificationRequestError,
  type MemberSubscription,
  type PublicSubscriptionPreferences,
  confirmPublicSubscription,
  previewPublicUnsubscribe,
  readMemberSubscriptions,
  readPublicPreferences,
  recordUnsubscribeReason,
  resubscribePublicSubscription,
  subscribeToPublicList,
  unsubscribePublicSubscription,
  updateMemberSubscriptions,
  updatePublicPreferences,
} from "./notificationApi";

type TurnstileApi = {
  remove: (widgetId: string | number) => void;
  render: (
    container: HTMLElement,
    options: {
      callback: (token: string) => void;
      "error-callback": () => void;
      "expired-callback": () => void;
      sitekey: string;
    },
  ) => string | number;
};

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

const turnstileSiteKey = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY;

function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof NotificationRequestError || error instanceof Error) {
    return error.message;
  }
  return fallback;
}

function SubscriptionPage({ children }: { children: ReactNode }) {
  return (
    <main className="subscription-page">
      <section className="subscription-card">{children}</section>
    </main>
  );
}

function TurnstileField({ onChange }: { onChange: (token: string | null) => void }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const widgetIdRef = useRef<string | number | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    if (!turnstileSiteKey || !loaded || !containerRef.current || widgetIdRef.current !== null) {
      return;
    }
    const turnstile = window.turnstile;
    if (!turnstile) {
      return;
    }

    widgetIdRef.current = turnstile.render(containerRef.current, {
      sitekey: turnstileSiteKey,
      callback: (token) => onChange(token),
      "error-callback": () => onChange(null),
      "expired-callback": () => onChange(null),
    });

    return () => {
      if (widgetIdRef.current !== null) {
        turnstile.remove(widgetIdRef.current);
        widgetIdRef.current = null;
      }
    };
  }, [loaded, onChange]);

  if (!turnstileSiteKey) {
    return (
      <p className="subscription-error" role="alert">
        This signup form is not configured yet. Please try again later.
      </p>
    );
  }

  return (
    <>
      <Script
        onLoad={() => setLoaded(true)}
        src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
        strategy="afterInteractive"
      />
      <div className="turnstile-widget" ref={containerRef} />
    </>
  );
}

export function SubscribeScreen({ publicId }: { publicId: string }) {
  const [email, setEmail] = useState("");
  const [firstName, setFirstName] = useState("");
  const [countryCode, setCountryCode] = useState("");
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [complete, setComplete] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!turnstileToken) {
      setError("Complete the security check before subscribing.");
      return;
    }

    setError("");
    setIsSubmitting(true);
    try {
      await subscribeToPublicList({
        public_id: publicId,
        email,
        first_name: firstName.trim() || null,
        country_code: countryCode || null,
        consent_text_version: "web-v1",
        turnstile_token: turnstileToken,
      });
      setComplete(true);
    } catch (requestError) {
      setError(errorMessage(requestError, "We could not start your subscription."));
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <SubscriptionPage>
      <div className="subscription-kicker">Stakes notifications</div>
      <h1>Subscribe</h1>
      {complete ? (
        <p className="subscription-success" role="status">
          Check your inbox to confirm your subscription.
        </p>
      ) : (
        <form className="subscription-form" onSubmit={submit}>
          <p>We will send a confirmation email before adding you to this list.</p>
          <label>
            Email address
            <input
              autoComplete="email"
              onChange={(event) => setEmail(event.target.value)}
              required
              type="email"
              value={email}
            />
          </label>
          <label>
            First name <span>(optional)</span>
            <input
              autoComplete="given-name"
              onChange={(event) => setFirstName(event.target.value)}
              type="text"
              value={firstName}
            />
          </label>
          <label>
            Country <span>(optional)</span>
            <select
              onChange={(event) => setCountryCode(event.target.value)}
              value={countryCode}
            >
              <option value="">Select country</option>
              <option value="AU">Australia</option>
              <option value="CA">Canada</option>
              <option value="GB">United Kingdom</option>
              <option value="US">United States</option>
            </select>
          </label>
          <TurnstileField onChange={setTurnstileToken} />
          {error && <p className="subscription-error" role="alert">{error}</p>}
          <button disabled={isSubmitting || !turnstileToken} type="submit">
            {isSubmitting ? "Subscribing…" : "Subscribe"}
          </button>
        </form>
      )}
    </SubscriptionPage>
  );
}

export function ConfirmSubscriptionScreen({ token }: { token: string }) {
  const [error, setError] = useState("");
  const [isConfirming, setIsConfirming] = useState(false);
  const [message, setMessage] = useState("");

  async function confirm() {
    if (!token) {
      setError("This confirmation link is incomplete.");
      return;
    }

    setError("");
    setIsConfirming(true);
    try {
      const result = await confirmPublicSubscription(token);
      setMessage(
        result.status === "already_confirmed"
          ? `You are already subscribed to ${result.list_name}.`
          : `You are subscribed to ${result.list_name}.`,
      );
    } catch (requestError) {
      setError(errorMessage(requestError, "We could not confirm this subscription."));
    } finally {
      setIsConfirming(false);
    }
  }

  return (
    <SubscriptionPage>
      <div className="subscription-kicker">Stakes notifications</div>
      <h1>Confirm your subscription</h1>
      {message ? (
        <p className="subscription-success" role="status">{message}</p>
      ) : (
        <>
          <p>Confirm that you want to receive this list's notifications.</p>
          {error && <p className="subscription-error" role="alert">{error}</p>}
          <button disabled={isConfirming || !token} onClick={() => void confirm()} type="button">
            {isConfirming ? "Confirming…" : "Confirm subscription"}
          </button>
        </>
      )}
    </SubscriptionPage>
  );
}

export function UnsubscribeScreen({ token }: { token: string }) {
  const [error, setError] = useState("");
  const [listName, setListName] = useState("");
  const [undoToken, setUndoToken] = useState("");
  const [reason, setReason] = useState("");
  const [isUndoing, setIsUndoing] = useState(false);
  const [isSavingReason, setIsSavingReason] = useState(false);
  const [undoMessage, setUndoMessage] = useState("");
  const unsubscribeRequestRef = useRef<
    Promise<[
      Awaited<ReturnType<typeof previewPublicUnsubscribe>>,
      Awaited<ReturnType<typeof unsubscribePublicSubscription>>,
    ]>
    | null
  >(null);

  useEffect(() => {
    if (!token) {
      setError("This unsubscribe link is incomplete.");
      return;
    }

    let isCurrent = true;
    unsubscribeRequestRef.current ??= Promise.all([
      previewPublicUnsubscribe(token),
      unsubscribePublicSubscription(token),
    ]);
    void unsubscribeRequestRef.current
      .then(([preview, result]) => {
        if (!isCurrent) return;
        setListName(result.list_name || preview.list_name);
        setUndoToken(result.undo_token);
      })
      .catch((requestError: unknown) => {
        if (isCurrent) {
          setError(errorMessage(requestError, "We could not unsubscribe this address."));
        }
      });

    return () => {
      isCurrent = false;
    };
  }, [token]);

  async function undo() {
    setError("");
    setIsUndoing(true);
    try {
      const result = await resubscribePublicSubscription(undoToken);
      setUndoMessage(`You are subscribed to ${result.list_name} again.`);
    } catch (requestError) {
      setError(errorMessage(requestError, "We could not restore this subscription."));
    } finally {
      setIsUndoing(false);
    }
  }

  async function saveReason(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!reason.trim()) return;
    setError("");
    setIsSavingReason(true);
    try {
      await recordUnsubscribeReason(token, reason.trim());
      setReason("");
    } catch (requestError) {
      setError(errorMessage(requestError, "We could not save your feedback."));
    } finally {
      setIsSavingReason(false);
    }
  }

  return (
    <SubscriptionPage>
      <div className="subscription-kicker">Stakes notifications</div>
      <h1>{undoMessage ? "Subscription restored" : "You are unsubscribed"}</h1>
      {undoMessage ? (
        <p className="subscription-success" role="status">{undoMessage}</p>
      ) : (
        <p>
          {listName ? `You will no longer receive ${listName}.` : "We are updating your subscription."}
        </p>
      )}
      {error && <p className="subscription-error" role="alert">{error}</p>}
      {undoToken && !undoMessage && (
        <button disabled={isUndoing} onClick={() => void undo()} type="button">
          {isUndoing ? "Restoring…" : "Undo"}
        </button>
      )}
      {undoToken && !undoMessage && (
        <form className="subscription-form subscription-feedback" onSubmit={saveReason}>
          <label>
            Why did you unsubscribe? <span>(optional)</span>
            <textarea
              maxLength={1000}
              onChange={(event) => setReason(event.target.value)}
              value={reason}
            />
          </label>
          <button disabled={isSavingReason || !reason.trim()} type="submit">
            {isSavingReason ? "Saving…" : "Share feedback"}
          </button>
        </form>
      )}
    </SubscriptionPage>
  );
}

function PublicPreferencesForm({ token }: { token: string }) {
  const [preferences, setPreferences] = useState<PublicSubscriptionPreferences | null>(null);
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [error, setError] = useState("");
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!token) {
      setError("This preferences link is incomplete.");
      return;
    }
    let isCurrent = true;
    void readPublicPreferences(token)
      .then((result) => {
        if (!isCurrent) return;
        setPreferences(result);
        setChoices(Object.fromEntries(result.lists.map((list) => [list.list_id, list.subscribed])));
      })
      .catch((requestError: unknown) => {
        if (isCurrent) setError(errorMessage(requestError, "We could not load your preferences."));
      });
    return () => {
      isCurrent = false;
    };
  }, [token]);

  async function save(unsubscribeAll = false) {
    if (!preferences) return;
    setError("");
    setIsSaving(true);
    try {
      const result = await updatePublicPreferences(
        token,
        resultChanges(preferences.lists, choices),
        unsubscribeAll,
      );
      setPreferences(result);
      setChoices(Object.fromEntries(result.lists.map((list) => [list.list_id, list.subscribed])));
    } catch (requestError) {
      setError(errorMessage(requestError, "We could not save your preferences."));
    } finally {
      setIsSaving(false);
    }
  }

  if (!preferences) {
    return <p className="subscription-loading">Loading preferences…</p>;
  }

  return (
    <>
      <p className="subscription-email">{preferences.email}</p>
      <SubscriptionChoices
        choices={choices}
        items={preferences.lists.map((list) => ({
          id: list.list_id,
          description: list.list_description,
          name: list.list_name,
        }))}
        onChange={(id, subscribed) => setChoices((current) => ({ ...current, [id]: subscribed }))}
      />
      {error && <p className="subscription-error" role="alert">{error}</p>}
      <div className="subscription-actions">
        <button disabled={isSaving} onClick={() => void save()} type="button">
          {isSaving ? "Saving…" : "Save preferences"}
        </button>
        <button
          className="subscription-danger-button"
          disabled={isSaving}
          onClick={() => void save(true)}
          type="button"
        >
          Unsubscribe from all
        </button>
      </div>
    </>
  );
}

function resultChanges(
  items: Array<{ list_id: string; subscribed: boolean }>,
  choices: Record<string, boolean>,
) {
  return items.map((item) => ({
    list_id: item.list_id,
    subscribed: choices[item.list_id] ?? item.subscribed,
  }));
}

function SubscriptionChoices({
  choices,
  items,
  onChange,
}: {
  choices: Record<string, boolean>;
  items: Array<{ id: string; name: string; description: string | null }>;
  onChange: (id: string, subscribed: boolean) => void;
}) {
  return (
    <div className="subscription-choices">
      {items.map((item) => (
        <label className="subscription-choice" key={item.id}>
          <span>
            <strong>{item.name}</strong>
            {item.description && <small>{item.description}</small>}
          </span>
          <input
            checked={choices[item.id] ?? false}
            onChange={(event) => onChange(item.id, event.target.checked)}
            type="checkbox"
          />
        </label>
      ))}
    </div>
  );
}

export function PreferencesScreen({ token }: { token: string }) {
  return (
    <SubscriptionPage>
      <div className="subscription-kicker">Stakes notifications</div>
      <h1>Email preferences</h1>
      <PublicPreferencesForm token={token} />
    </SubscriptionPage>
  );
}

async function browserAccessToken(): Promise<string | null> {
  const supabase = getSupabaseClient();
  if (!supabase) {
    return process.env.NEXT_PUBLIC_LOCAL_API_AUTH_TOKEN ?? null;
  }
  const { data, error } = await supabase.auth.getSession();
  if (error) {
    throw error;
  }
  return data.session?.access_token ?? null;
}

export function MemberPreferencesScreen() {
  const [subscriptions, setSubscriptions] = useState<MemberSubscription[] | null>(null);
  const [choices, setChoices] = useState<Record<string, boolean>>({});
  const [accountId, setAccountId] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    let isCurrent = true;
    void (async () => {
      try {
        const nextToken = await browserAccessToken();
        if (!nextToken) {
          throw new Error("Sign in to manage notification preferences.");
        }
        const me = await stakesApi.me(nextToken);
        if (!me.activePlatformAccountId) {
          throw new Error("Choose an active platform account before managing preferences.");
        }
        const result = await readMemberSubscriptions(me.activePlatformAccountId, nextToken);
        if (!isCurrent) return;
        setToken(nextToken);
        setAccountId(me.activePlatformAccountId);
        setSubscriptions(result);
        setChoices(Object.fromEntries(result.map((item) => [item.list_id, item.subscribed])));
      } catch (requestError) {
        if (isCurrent) setError(errorMessage(requestError, "We could not load your preferences."));
      }
    })();
    return () => {
      isCurrent = false;
    };
  }, []);

  async function save() {
    if (!subscriptions || !token || !accountId) return;
    setError("");
    setIsSaving(true);
    try {
      const result = await updateMemberSubscriptions(
        accountId,
        resultChanges(subscriptions, choices),
        token,
      );
      setSubscriptions(result);
      setChoices(Object.fromEntries(result.map((item) => [item.list_id, item.subscribed])));
    } catch (requestError) {
      setError(errorMessage(requestError, "We could not save your preferences."));
    } finally {
      setIsSaving(false);
    }
  }

  return (
    <SubscriptionPage>
      <div className="subscription-kicker">Stakes account settings</div>
      <h1>Notification preferences</h1>
      {subscriptions ? (
        <>
          <SubscriptionChoices
            choices={choices}
            items={subscriptions.map((item) => ({
              id: item.list_id,
              name: item.name,
              description: item.description,
            }))}
            onChange={(id, subscribed) => setChoices((current) => ({ ...current, [id]: subscribed }))}
          />
          <button disabled={isSaving} onClick={() => void save()} type="button">
            {isSaving ? "Saving…" : "Save preferences"}
          </button>
        </>
      ) : (
        <p className="subscription-loading">Loading preferences…</p>
      )}
      {error && <p className="subscription-error" role="alert">{error}</p>}
    </SubscriptionPage>
  );
}
