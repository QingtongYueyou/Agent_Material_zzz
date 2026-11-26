import type { SparkRenderer } from "@sparkjsdev/spark";

// Spark 2.0 clears lodDirty BEFORE awaiting traversal. Flags alone are insufficient.
function updatesApplied(spark: SparkRenderer): boolean {
  const pager = spark.pager;
  return !spark.sorting && !spark.sortDirty && !spark.lodDirty && !spark.dirty
    && spark.sortTimeoutId === -1 && spark.updateTimeoutId === -1
    && spark.lastLod === spark.currentLod
    && spark.lodInitQueue.length === 0 && spark.lodUpdates.length === 0
    && spark.current.mappingVersion === spark.display.mappingVersion
    && (!pager || (pager.fetchers.length === 0 && pager.fetched.length === 0
      && pager.newUploads.length === 0 && pager.readyUploads.length === 0
      && pager.lodTreeUpdates.length === 0));
}

export function captureSceneReadiness(spark: SparkRenderer) {
  return {
    ready: updatesApplied(spark) && spark.lodWorker?.queue == null,
    currentVersion: spark.current.version,
    displayVersion: spark.display.version,
    lod: spark.currentLod,
    sortTime: spark.lastSortTime,
  };
}

export function renderedSceneIsReady(spark: SparkRenderer, before: ReturnType<typeof captureSceneReadiness>): boolean {
  // Spark assigns draw uniforms before its preUpdate. Newly applied results must
  // be drawn on a subsequent frame, not mistaken for the frame that launched them.
  // Do not test worker.queue after render: even a no-op LOD callback awaits cleanup.
  return before.ready && updatesApplied(spark)
    && before.currentVersion === spark.current.version
    && before.displayVersion === spark.display.version
    && before.lod === spark.currentLod && before.sortTime === spark.lastSortTime;
}
