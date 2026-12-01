"use client";
import { useState } from "react";
import useSWR from "swr";
import { toast } from "sonner";
import Link from "next/link";
import { api } from "@/features/drives/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
type PublicationState={title:string;creator_name:string;published:boolean};
export function Publication({id}:{id:string}) {
  const {data,error,mutate}=useSWR<PublicationState>(`/jobs/${id}/publication`,api);
  const [pending,setPending]=useState(false);
  async function save(form:React.FormEvent<HTMLFormElement>) {
    form.preventDefault();const values=new FormData(form.currentTarget);setPending(true);
    try { await api(`/jobs/${id}/publication`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({title:values.get("title"),creator_name:values.get("creator_name"),published:!data?.published})});await mutate();toast.success(data?.published?"World is private":"Published to Explore"); }
    catch(e){toast.error((e as Error).message);}finally{setPending(false);}
  }
  if(error)return <p role="alert" className="my-6 text-sm text-muted-foreground">Sharing is unavailable. <button className="underline" onClick={()=>mutate()}>Try again</button></p>;
  if(!data)return <p role="status" className="my-6 text-sm text-muted-foreground">Loading sharing settings…</p>;
  return <form onSubmit={save} className="my-8 space-y-4 rounded-md border p-5" key={data.published?"published":"private"}>
    <h2 className="font-medium">{data.published?"Published on Explore":"Private world"}</h2>
    <p className="text-sm text-muted-foreground">{data.published?"Anyone can view this video and interactive world. Make it private to remove access through Rig.":"Publish your rendered video and interactive world for anyone to view. Original camera clips stay private."}</p>
    <div className="grid gap-4 sm:grid-cols-2"><div className="space-y-2"><Label htmlFor="world-title">World title</Label><Input id="world-title" name="title" defaultValue={data.title} maxLength={120} required readOnly={data.published}/></div><div className="space-y-2"><Label htmlFor="creator-name">Public creator name</Label><Input id="creator-name" name="creator_name" defaultValue={data.creator_name} maxLength={60} required readOnly={data.published}/></div></div>
    <div className="flex items-center gap-4"><Button disabled={pending} variant={data.published?"outline":"default"}>{pending?"Saving…":data.published?"Make private":"Publish to Explore"}</Button>{data.published&&<Link href={`/explore/${id}`} className="text-sm underline">View public world</Link>}</div>
  </form>;
}
