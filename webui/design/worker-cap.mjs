// TWO WORKERS AT MOST outside CI. The machine that runs the suite by hand also serves production, and
// vitest takes one worker per core when nothing says otherwise. Set on the resolved configuration, so
// `--maxWorkers` on the command line does not raise it. Only GitHub's own variable lifts it: `CI=1`
// is typed by hand to stop the watch mode.

export const LOCAL_MAX_WORKERS = 2;

export function capWorkers(asked, environment = process.env) {
  if (environment.GITHUB_ACTIONS === "true") return asked;
  return Math.min(asked || LOCAL_MAX_WORKERS, LOCAL_MAX_WORKERS);
}

export function workerCap(environment = process.env) {
  return {
    name: "worker-cap",
    configureVitest({ vitest, project }) {
      for (const config of [vitest.config, project.config]) {
        config.maxWorkers = capWorkers(config.maxWorkers, environment);
      }
    },
  };
}
