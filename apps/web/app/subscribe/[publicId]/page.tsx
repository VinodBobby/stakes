import { SubscribeScreen } from "../../../features/notifications/subscriptionScreens";

export default async function SubscribePage({
  params,
}: {
  params: Promise<{ publicId: string }>;
}) {
  const { publicId } = await params;
  return <SubscribeScreen publicId={publicId} />;
}
