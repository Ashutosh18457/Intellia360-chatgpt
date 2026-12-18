import { NextResponse } from "next/server";
import { clearSessionCookie, getSession } from "@/lib/auth/session";
import { clearTutorMemoryForStudent } from "@/lib/ai/tutorMemory";
import type { AuthResponse } from "@intellia360/shared/types/auth";

export async function POST() {
  try {
    const session = await getSession();
    if (session?.sub) {
      clearTutorMemoryForStudent(session.sub);
    }
    await clearSessionCookie();
    return NextResponse.json<AuthResponse>(
      { success: true, message: "Logged out successfully" },
      { status: 200 }
    );
  } catch (error) {
    console.error("[auth/logout]", error);
    return NextResponse.json<AuthResponse>(
      { success: false, message: "An unexpected error occurred" },
      { status: 500 }
    );
  }
}
