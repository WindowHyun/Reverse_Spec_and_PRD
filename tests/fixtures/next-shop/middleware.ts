import { NextResponse } from "next/server";
export function middleware(req: any) { if (!req.cookies.get("token")) return NextResponse.redirect(new URL("/login", req.url)); }
export const config = { matcher: ["/cart/:path*", "/admin/:path*"] };
