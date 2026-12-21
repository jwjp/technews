import { validSavedArticle } from "./storage.js";

// Keep the recent list usable even when the archive is temporarily unavailable.
export async function fetchArchive(generatedAt, request = fetch, wait = ms => new Promise(resolve => setTimeout(resolve, ms))) {
  const delays = [0, 1000, 3000];
  for (const [attempt, delay] of delays.entries()) {
    if (delay) await wait(delay);
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await request("./data/archive.json", {
        headers: {"X-Moaread-Generation": generatedAt},
        cache: "no-cache", signal: controller.signal,
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (data.generatedAt !== generatedAt) {
        throw new Error("Archive and recent articles are from different collections");
      }
      if (!Array.isArray(data.articles) || !data.articles.length || !data.articles.every(validSavedArticle)) {
        throw new Error("Invalid archive");
      }
      return data.articles;
    } catch (error) {
      if (attempt === delays.length - 1) throw error;
    } finally {
      clearTimeout(timeout);
    }
  }
}
