"use client";

import Link from "next/link";
import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { getGuide } from "@/lib/api";

// First start opens the connection screen; later the job board is the home screen. A static export cannot redirect on the server.
export default function Home() {
  const router = useRouter();
  useEffect(() => {
    void getGuide().then(({ steps }) => steps.configure_target || steps.demo_run ? "/jobs/" : "/connect/", () => "/jobs/").then(home => router.replace(home));
  }, [router]);
  return <main><p><Link href="/jobs/">Jobs</Link></p></main>;
}
