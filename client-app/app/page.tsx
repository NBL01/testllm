"use client";

import Link from "next/link";
import { useEffect } from "react";
import { useRouter } from "next/navigation";

// The job board is the home screen; a static export cannot redirect on the server.
export default function Home() {
  const router = useRouter();
  useEffect(() => { router.replace("/jobs/"); }, [router]);
  return <main><p><Link href="/jobs/">Jobs</Link></p></main>;
}
