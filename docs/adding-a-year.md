# Adding a year

1. Crawl and publish the year's crawls as usual (see the README), so its
   captures are in go-archive-tgno.
2. Add it to the end of [`years.yaml`](../years.yaml):

   ```yaml
     - path: tg27
       title: "The Gathering 2027 - <name>"
       type: warc
       repo: go-archive-tgno
       collection: tgno
       url: https://www.tg.no/
       time: "20270330"
   ```

   `time` is the crawl a visit to `/tg27` starts from, usually the end crawl:
   the date and time in its folder name under `tgno/records/`. Keep the quotes.
3. Open a pull request. CI builds the images and stops on a mistake in
   `years.yaml`.
4. After the merge, deploy the new image tags (the commit SHA) in
   sys-k8s-workloads. The sync picks up the new year within the hour.
