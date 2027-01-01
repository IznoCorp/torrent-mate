export declare const LOCAL_MAX_WORKERS: number;

type Environment = Record<string, string | undefined>;
type Resolved = { config: { maxWorkers?: number } };

export declare function capWorkers(asked: number | undefined, environment?: Environment): number | undefined;

export declare function workerCap(environment?: Environment): {
  name: string;
  configureVitest(context: { vitest: Resolved; project: Resolved }): void;
};
