import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { api, ApiError, type Boards } from "../api";
import { Icon, Loading } from "./Servers";

export default function Leaderboards() {
  const { id = "" } = useParams();
  const [data, setData] = useState<Boards | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    api.boards(id).then(setData).catch(setError);
  }, [id]);

  if (error) {
    return (
      <section className="page">
        <h1 className="title">Leaderboards</h1>
        <p className="lede">{error.message} An admin can switch them on under prefix and timezone settings.</p>
      </section>
    );
  }
  if (!data) return <Loading />;

  return (
    <section className="page">
      <div className="server-head">
        <Icon server={data.server} size={64} />
        <div>
          <h1 className="title">{data.server.name}</h1>
          <p className="row-sub">Leaderboards, updated every minute</p>
        </div>
      </div>
      <div className="boards">
        {data.boards.map((b) => (
          <section key={b.title} className="lb" aria-label={b.title}>
            <h2 className="group-name">{b.title}</h2>
            {b.rows.length === 0 ? (
              <p className="help">Nobody yet.</p>
            ) : (
              <ol>
                {b.rows.map((r) => (
                  <li key={r.rank} className={r.rank === 1 ? "first" : undefined}>
                    <span className="lb-rank">{r.rank}</span>
                    <img src={r.avatar} alt="" width={32} height={32} loading="lazy" />
                    <span className="lb-name">{r.name}</span>
                    <span className="lb-value">
                      {r.value.toLocaleString()} <span className="help">{b.unit}</span>
                    </span>
                  </li>
                ))}
              </ol>
            )}
          </section>
        ))}
      </div>
    </section>
  );
}
