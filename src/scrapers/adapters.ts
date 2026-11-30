import { BulldogjobAdapter } from "./bulldogjob";
import { HimalayasAdapter } from "./himalayas";
import { JustJoinItAdapter } from "./justjoinit";
import { NoFluffJobsAdapter } from "./nofluffjobs";
import { PracujPlAdapter } from "./pracujpl";
import { RemoteOkAdapter } from "./remoteok";
import { TheSmartJobsAdapter } from "./thesmartjobs";
import { WeWorkRemotelyAdapter } from "./weworkremotely";
import type { SourceAdapterMap } from "./types";

export function createSourceAdapters(): SourceAdapterMap {
  return {
    justjoinit: new JustJoinItAdapter(),
    nofluffjobs: new NoFluffJobsAdapter(),
    bulldogjob: new BulldogjobAdapter(),
    pracujpl: new PracujPlAdapter(),
    thesmartjobs: new TheSmartJobsAdapter(),
    weworkremotely: new WeWorkRemotelyAdapter(),
    remoteok: new RemoteOkAdapter(),
    himalayas: new HimalayasAdapter()
  };
}
