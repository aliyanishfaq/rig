import { DriveDetail } from "@/features/drives/drive-detail";
export default async function Drive({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <DriveDetail id={id} />;
}
