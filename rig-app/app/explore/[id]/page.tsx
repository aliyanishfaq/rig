import { PublicWorld } from "@/features/worlds/public-world";
export default async function Page({params}:{params:Promise<{id:string}>}) {
  return <PublicWorld id={(await params).id} />;
}
