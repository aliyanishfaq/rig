"use client";
import useSWR from "swr";
import Link from "next/link";
import { api } from "@/features/drives/api";
import { InteractiveViewer } from "@/features/viewer/interactive-viewer";
import { Tabs,TabsList,TabsTrigger,TabsContent } from "@/components/ui/tabs";
import type { World } from "./explore";
export function PublicWorld({id}:{id:string}) {
  const {data,error}=useSWR<World>(`/explore/${id}`,api,{refreshInterval:15000});
  if(error)return <div role="alert"><h1 className="text-2xl font-semibold">This world isn’t available</h1><p className="mt-3 text-muted-foreground">It may have been made private, or the service is unavailable.</p><Link className="mt-6 block underline" href="/explore">Back to Explore</Link></div>;
  if(!data)return <p role="status">Loading world…</p>;
  const base=`/api/pipeline/explore/${id}/assets`;
  return <><Link href="/explore" className="text-sm text-muted-foreground">Explore</Link><h1 className="mt-5 text-3xl font-semibold">{data.title}</h1><p className="mb-8 mt-2 text-muted-foreground">{data.creator_name}</p><Tabs defaultValue="video"><TabsList><TabsTrigger value="video">Video</TabsTrigger><TabsTrigger value="world">Interactive world</TabsTrigger></TabsList><TabsContent value="video"><video controls playsInline preload="metadata" poster={`${base}/poster.jpg`} src={`${base}/video.mp4`} className="mt-5 w-full rounded-md bg-black" /></TabsContent><TabsContent value="world"><InteractiveViewer src={`${base}/replay/index.html`} /></TabsContent></Tabs></>;
}
