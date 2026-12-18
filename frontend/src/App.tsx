import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell, ProjectLayout } from "@/components/layout";
import Landing from "@/pages/Landing";
import Dashboard from "@/pages/Dashboard";
import NewProject from "@/pages/NewProject";
import Writer from "@/pages/project/Writer";
import Analysis from "@/pages/project/Analysis";
import Studio from "@/pages/project/Studio";
import Design from "@/pages/project/Design";
import Production from "@/pages/project/Production";
import QA from "@/pages/project/QA";
import Publish from "@/pages/project/Publish";
import Timeline from "@/pages/project/Timeline";

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<Landing />} />
        <Route path="dashboard" element={<Dashboard />} />
        <Route path="new" element={<NewProject />} />
        <Route path="projects/:pid" element={<ProjectLayout />}>
          <Route index element={<Navigate to="analysis" replace />} />
          <Route path="analysis" element={<Analysis />} />
          <Route path="writer" element={<Writer />} />
          <Route path="studio" element={<Studio />} />
          <Route path="design" element={<Design />} />
          <Route path="production" element={<Production />} />
          <Route path="qa" element={<QA />} />
          <Route path="publish" element={<Publish />} />
          <Route path="timeline" element={<Timeline />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
