import { useEffect, useState } from "react";
import { getProfile, type Profile as ProfileData } from "./api";

export default function Profile() {
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    getProfile().then(setProfile).catch(() => setFailed(true));
  }, []);

  if (failed) return <section className="profile">Couldn't load your profile. Open this page again to retry.</section>;
  if (!profile) return null;

  return (
    <section className="profile" aria-label="Profile">
      <h2>{profile.name}</h2>
      {profile.vehicles.length === 0 && <p>No vehicle on file.</p>}
      {profile.vehicles.map((v) => (
        <div key={v.id} className="vehicle">
          <h3>{v.year} {v.make} {v.model}</h3>
          <dl>
            <dt>Year</dt><dd>{v.year}</dd>
            <dt>Make</dt><dd>{v.make}</dd>
            <dt>Model</dt><dd>{v.model}</dd>
            <dt>Trim</dt><dd>{v.trim}</dd>
          </dl>
        </div>
      ))}
    </section>
  );
}
