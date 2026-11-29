const assert = require('node:assert/strict')
const fs = require('node:fs')
const {test} = require('node:test')
const path = require('node:path')

const workflowPath = path.join(__dirname, '..', 'workflows', 'pr-status.yml')
const linePrefix = '          script: |\n'
const yaml = fs.readFileSync(workflowPath, 'utf8').replaceAll('\r\n', '\n')
const script = yaml.split(linePrefix)[1].split('\n')
  .filter(line => line.startsWith('            '))
  .map(line => line.slice(12))
  .join('\n')
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const summarize = new AsyncFunction('context', 'github', 'core', script)

const head = 'a'.repeat(40)
const labels = ['review: memory', 'review: automation']
const marker = '<!-- ud-ci-status -->'
const repo = {id: 4, name: 'universal-developer'}
const fork = {id: 7, owner: {login: 'contributor'}}
const ci = {id: 11, path: '.github/workflows/ci.yml'}
const checks = ['UD Linux 3.11', 'UD Linux 3.15', 'UD Windows 3.11', 'UD Windows 3.15', 'UD Required']

function fixture() {
  const run = {
    id: 35, event: 'pull_request', workflow_id: ci.id, status: 'completed',
    run_attempt: 1, run_number: 3, repository: repo,
    head_repository: fork, head_branch: 'topic', head_sha: head, pull_requests: [],
  }
  const pr = {
    number: 63, state: 'open', base: {repo},
    head: {repo: fork, ref: 'topic', sha: head}, labels: [{name: 'help wanted'}],
  }
  const state = {
    run, pr, files: [{filename: 'ud/recovery.py'}, {filename: '.github/workflows/ci.yml'}],
    jobs: checks.map(name => ({name, conclusion: 'success'})), alternatives: [], comments: [],
  }
  const calls = []
  const context = {
    repo: {owner: 'maintainer', repo: repo.name},
    payload: {repository: repo, workflow_run: structuredClone(run)},
  }
  const github = {
    paginate: async (fn, args) => fn(args),
    rest: {
      actions: {
        getWorkflow: async () => ({data: ci}),
        getWorkflowRun: async () => ({data: state.run}),
        listWorkflowRuns: async () => ({data: {workflow_runs: [state.run, ...state.alternatives]}}),
        listJobsForWorkflowRunAttempt: async () => ({data: {jobs: state.jobs}}),
      },
      pulls: {
        list: async args => {
          assert.equal(args.head, 'contributor:topic')
          return [state.pr]
        },
        get: async () => ({data: state.pr}),
        listFiles: async () => state.files,
      },
      issues: {
        listComments: async () => state.comments,
        getLabel: async () => { throw {status: 404} },
        createLabel: async args => calls.push(['label', args]),
        addLabels: async args => calls.push(['add', args]),
        removeLabel: async args => calls.push(['remove', args]),
        createComment: async args => calls.push(['create', args]),
        updateComment: async args => calls.push(['update', args]),
      },
    },
  }
  const core = {
    notice: message => calls.push(['notice', message]),
    warning: message => calls.push(['warning', message]),
  }
  return {state, context, github, core, calls}
}

function invoke({context, github, core}) {
  return summarize(context, github, core)
}

test('identifies an external pull request from verified run metadata and publishes scoped status', async () => {
  const f = fixture()
  await invoke(f)
  const comment = f.calls.find(([type]) => type === 'create')[1]
  assert.equal(comment.issue_number, 63)
  assert.match(comment.body, new RegExp(head))
  assert.match(comment.body, /actions\/runs\/35/)
  assert.match(comment.body, /UD Required \| PASS/)
  assert.deepEqual(f.calls.find(([type]) => type === 'add')[1].labels, labels)
})

test('updates the existing action comment and ignores an imitation by the contributor', async () => {
  const f = fixture()
  f.state.comments = [
    {id: 9, body: marker + '\nuser message', user: {login: 'contributor', type: 'User'}},
    {id: 10, body: marker + '\nprevious status', user: {login: 'github-actions[bot]', type: 'Bot'}},
  ]
  f.state.jobs[0].conclusion = 'skipped'
  f.state.jobs[4].conclusion = 'failure'
  f.state.jobs.push({name: 'unrelated | [click](https://invalid.example)', conclusion: 'success'})
  await invoke(f)
  assert.ok(!f.calls.some(([type]) => type === 'create'))
  const comment = f.calls.find(([type]) => type === 'update')[1]
  assert.equal(comment.comment_id, 10)
  assert.match(comment.body, /UD Linux 3.11 \| SKIP/)
  assert.match(comment.body, /UD Required \| FAIL/)
  assert.doesNotMatch(comment.body, /invalid\.example/)
})

test('leaves the current report alone after a new commit or newer run', async () => {
  const olderRevision = fixture()
  olderRevision.state.pr.head.sha = 'b'.repeat(40)
  await invoke(olderRevision)
  assert.deepEqual(olderRevision.calls.map(([type]) => type), ['notice'])

  const olderRun = fixture()
  olderRun.state.alternatives = [{...olderRun.state.run, id: 36, run_number: 4, status: 'queued'}]
  await invoke(olderRun)
  assert.deepEqual(olderRun.calls.map(([type]) => type), ['notice'])
})

test('rejects mismatched workflow identity, non-PR events and overwritten run attempts', async () => {
  for (const corrupt of [
    state => { state.run.workflow_id = 99 },
    state => { state.run.event = 'push' },
    state => { state.run.run_attempt = 2 },
    state => { state.run.repository = {id: 123} },
  ]) {
    const f = fixture()
    corrupt(f.state)
    await invoke(f)
    assert.deepEqual(f.calls, [])
  }
})

test('preserves unrelated labels and removes an obsolete managed review area', async () => {
  const f = fixture()
  f.state.files = []
  f.state.pr.labels.push({name: 'review: memory'})
  await invoke(f)
  assert.deepEqual(f.calls.filter(([type]) => type === 'remove').map(([, args]) => args.name), ['review: memory'])
})
