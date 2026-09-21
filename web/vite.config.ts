import {defineConfig} from "vitest/config";import react from "@vitejs/plugin-react";export default defineConfig({plugins:[react()],base:"/static/",build:{outDir:"../src/shengshu_bot/workbench/static",emptyOutDir:true},test:{environment:"jsdom",setupFiles:"./src/setup.ts",globals:true,include:["src/**/*.test.tsx"]}});





