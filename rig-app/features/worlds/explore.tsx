"use client";
import Link from "next/link";
import useSWR from "swr";
import { useState } from "react";
import { api } from "@/features/drives/api";
import { Button } from "@/components/ui/button";
export type World = { id:string; title:string; creator_name:string; published_at:string };
export function Explore() {
  const [offset,setOffset]=useState(0);
  const {data,error,mutate}=useSWR<{worlds:World[];next_offset:number|null}>(`/explore?offset=${offset}`,api);
  return <>
    <h1 className="text-4xl font-semibold">Explore</h1>
    <p className="mb-10 mt-3 text-muted-foreground">Videos and worlds shared by the Rig community.</p>
    {error ? <div role="alert"><p>Explore is temporarily unavailable.</p><Button onClick={()=>mutate()} variant="outline" className="mt-4">Try again</Button></div>
    : !data ? <p role="status">Loading worlds…</p>
    : !data.worlds.length ? <div className="border rounded-md py-20 text-center"><h2 className="text-xl font-medium">No published worlds yet</h2><p className="mt-3 text-muted-foreground">Create a world and choose Publish to share it here.</p><Button asChild className="mt-6"><Link href="/drives/new">Create a world</Link></Button></div>
    : <div className="grid gap-6 sm:grid-cols-2 xl:grid-cols-3">{data.worlds.map(w=><Link key={w.id} href={`/explore/${w.id}`} className="overflow-hidden rounded-md border bg-card hover:shadow-sm"><img src={`/api/pipeline/explore/${w.id}/assets/poster.jpg`} alt={w.title} className="aspect-video w-full object-cover bg-muted"/><div className="p-4"><h2 className="font-medium">{w.title}</h2><p className="mt-1 text-sm text-muted-foreground">{w.creator_name}</p></div></Link>)}</div>}
    <div className="mt-8 flex gap-3">{offset>0&&<Button variant="outline" onClick={()=>setOffset(Math.max(0,offset-24))}>Previous</Button>}{data?.next_offset!=null&&<Button variant="outline" onClick={()=>setOffset(data.next_offset!)}>Next</Button>}</div>
  </>;
}
