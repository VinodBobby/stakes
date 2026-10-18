import { UnsubscribeScreen } from "../../features/notifications/subscriptionScreens";
import { apiBaseUrl } from "../../features/notifications/notificationApi";

export default async function UnsubscribePage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token = "" } = await searchParams;
  const action = `${apiBaseUrl}/subscriptions/unsubscribe?token=${encodeURIComponent(token)}`;

  return (
    <>
      <UnsubscribeScreen token={token} />
      <noscript>
        <main className="subscription-page">
          <section className="subscription-card">
            <h1>Unsubscribe</h1>
            {token ? (
              <form action={action} method="post">
                <button type="submit">Unsubscribe</button>
              </form>
            ) : (
              <p>This unsubscribe link is incomplete.</p>
            )}
          </section>
        </main>
      </noscript>
    </>
  );
}
