#!/usr/bin/env ruby
# frozen_string_literal: true

require "json"
require "open3"
require "optparse"
require "set"
require "tempfile"

MAX_CARDS = 20
OPTION_RE = /\A([A-D])\.\s+(.+)\z/u
CHOICE_HEADER_RE = /\AQ:\s*.+（\*\*([A-D](?:,[A-D])*)\*\*）\z/u
BOLD_RE = /\*\*[^*\n]+\*\*/u
WHOLE_BOLD_RE = /\A\*\*[^*\n]+\*\*\z/u
CLOZE_SYNTAX_RE = /\{\{c\d+::/u
LABEL_PREFIX_RE = /(?:^|\n)\s*(?:正面|背面)\s*[：:]/u
PAREN_MATH_RE = /\\\(|\\\)/u
ANSWER_LINE_RE = /^\s*Answer\s*[：:]/iu
EXPLANATION_LINE_RE = /^\s*解析\s*[：:]/u
OPTION_MARK_RE = /(?:[✓✔]|\[[xX]\])/u
FRONT_HINT_RE = /[?？]|\{\{.+?\}\}/u
PAPER_LOCAL_REF_RE = /(?:(?:目标函数|位置约束|约束|不等式|公式|方程|(?<![方模形格])式|\b(?i:Constraint|Equation|Eq\.?|Inequality|Objective))\s*[（(]\s*\d{1,3}[a-z]?\s*[）)]|(?:定理|命题|引理|推论|位置约束|约束|不等式|公式|目标函数)\s*\d{1,3}[a-z]?(?![\d.%个项类种条步维行列层组次倍分秒年月日页])|\b(?i:Constraint|Equation|Eq\.?|Proposition|Theorem|Lemma|Corollary)\s+\d{1,3}[a-z]?\b)/u
AUTHOR_LOCAL_LABEL_RE = /(?:(?:模型|算法|方法|方案)\s*(?<zh_code>[A-Z]\d{1,2}|[A-Z](?![a-zA-Z*+])|[一二三四五六七八九十])(?![\d.%个项类种条步维行列层组次倍])|\b(?i:Model|Formulation|Algorithm|Method|Heuristic|Procedure)\s+(?<en_code>[A-Z]\d{1,2}|[A-Z](?![a-zA-Z*+])|\d{1,2})\b)/u
FOOTNOTE_DEF_RE = /^\[\^\d+\]:.*$/u
INVERTED_CAUSE_RE = /(?:这也|这正是|这就是)[^。\n]{2,40}的原因/u
LIST_OR_OPTION_LINE_RE = /\A\s*(?:[-*+]\s|\d+[.)、]\s|[A-D]\.\s|Q:\s|\$\$)/u
MAX_PROSE_SENTENCE_CHARS = 120
QA_QUESTION_MAX_CHARS = 65
QA_MAX_BOLD_SPANS = 3
QA_MAX_BOLD_CHARS = 60
CLOZE_MAX_MAIN_CHARS = 100
CLOZE_MAX_BLANK_CHARS = 20
CHOICE_MAX_FRONT_CHARS = 160
SET_ENUM_Q_RE = /(?:哪[三四五六七八九十几]\s*[项个类种条步]|列出全部|包括哪(?:些|几))/u
COMPOUND_Q_RE = /(?:分别[^。？！?\n]*(?:什么|哪|如何|为何|有何)|(?:什么|哪|如何|为何|有何)[^。？！?\n]*[，,；;][^。？！?\n]*(?:什么|哪|如何|为何|有何))/u

options = {}
OptionParser.new do |parser|
  parser.banner = "Usage: audit-candidates.rb --ir <cards.json>"
  parser.on("--ir PATH", "mn-distill minimum IR") { |path| options[:ir] = path }
end.parse!

abort("missing --ir PATH") unless options[:ir]

issues = []
warnings = []
type_counts = Hash.new(0)
answer_positions = Hash.new(0)
front_sync_count = 0
deck_sync_count = 0
tree_only_count = 0
image_card_count = 0

begin
  data = JSON.parse(File.read(options[:ir], encoding: "UTF-8"))
rescue StandardError => error
  puts JSON.pretty_generate(
    ok: false,
    issues: ["cannot read IR: #{error.message}"],
    warnings: []
  )
  exit 1
end

issues << "IR root must be an object" unless data.is_a?(Hash)
if data.is_a?(Hash) && data["groups"].is_a?(Array)
  groups = data["groups"]
  if groups.empty?
    puts JSON.pretty_generate(ok: false, batch: true, groupCount: 0, issues: ["groups must be a non-empty array"], warnings: [])
    exit 1
  end
  agg_issues = []
  agg_warnings = []
  agg_types = Hash.new(0)
  agg_pos = Hash.new(0)
  total_cards = 0
  total_deck = 0
  total_tree_only = 0
  total_front = 0
  total_img = 0
  group_results = []
  groups.each_with_index do |grp, idx|
    unless grp.is_a?(Hash)
      agg_issues << "group[#{idx}] must be an object"
      next
    end
    merged = {}
    %w[reviewDeckId skipReviewDeck inboxNoteId skipInbox markSourceOrange].each do |k|
      merged[k] = data[k] if data.key?(k) && !grp.key?(k)
    end
    merged.merge!(grp)
    Tempfile.create(["audit-group-#{idx}", ".json"]) do |tf|
      tf.write(JSON.generate(merged))
      tf.flush
      out, _st = Open3.capture2(RbConfig.ruby, __FILE__, "--ir", tf.path)
      res = JSON.parse(out)
      group_results << res
      total_cards += res["cardCount"].to_i
      total_deck += res["deckSyncCount"].to_i
      total_tree_only += res["treeOnlyCount"].to_i
      total_front += res["frontSyncCount"].to_i
      total_img += res["imageCardCount"].to_i
      (res["typeCounts"] || {}).each { |k, v| agg_types[k] += v.to_i }
      (res["answerPositions"] || {}).each { |k, v| agg_pos[k] += v.to_i }
      (res["issues"] || []).each { |m| agg_issues << "[group #{idx + 1}] #{m}" }
      (res["warnings"] || []).each { |m| agg_warnings << "[group #{idx + 1}] #{m}" }
    end
  end
  if total_cards > MAX_CARDS
    agg_issues << "total cards across groups (#{total_cards}) exceeds MAX_CARDS (#{MAX_CARDS})"
  end
  puts JSON.pretty_generate(
    ok: agg_issues.empty?,
    batch: true,
    groupCount: groups.length,
    cardCount: total_cards,
    deckSyncCount: total_deck,
    treeOnlyCount: total_tree_only,
    frontSyncCount: total_front,
    imageCardCount: total_img,
    typeCounts: agg_types,
    answerPositions: agg_pos,
    issues: agg_issues,
    warnings: agg_warnings,
    groups: group_results
  )
  exit(agg_issues.empty? ? 0 : 1)
end

unless data.is_a?(Hash) && data["sourceNoteId"].is_a?(String) &&
       !data["sourceNoteId"].empty?
  issues << "sourceNoteId must be a non-empty string"
end

if data.is_a?(Hash) && data.key?("reviewDeckId") && !data["reviewDeckId"].nil?
  unless data["reviewDeckId"].is_a?(String) && !data["reviewDeckId"].strip.empty?
    issues << "reviewDeckId must be a non-empty string when provided"
  end
end

if data.is_a?(Hash) && data.key?("inboxNoteId") && !data["inboxNoteId"].nil?
  unless data["inboxNoteId"].is_a?(String) && !data["inboxNoteId"].strip.empty?
    issues << "inboxNoteId must be a non-empty string when provided"
  end
end

%w[skipReviewDeck skipInbox markSourceOrange].each do |flag_key|
  next unless data.is_a?(Hash) && data.key?(flag_key) && !data[flag_key].nil?

  unless [true, false].include?(data[flag_key])
    issues << "#{flag_key} must be a boolean when provided"
  end
end

skip_review_deck = data.is_a?(Hash) && data["skipReviewDeck"] == true

cards = data.is_a?(Hash) ? data["cards"] : nil
unless cards.is_a?(Array) && cards.length.between?(1, MAX_CARDS)
  issues << "cards must be an array containing 1–#{MAX_CARDS} items"
  cards = []
end

def split_markdown_blocks(body)
  body.strip.split(/\n\s*\n/u, 2).map(&:strip)
end

def clean_prose_len(text)
  text.to_s
      .gsub(/\$\$[^$]*?\$\$|\$[^$\n]+\$|\[\^\d+\]|\*\*|`/u, "")
      .gsub(/\s+/u, " ")
      .strip
      .length
end

def check_qa_atomicity(question, body, label, warnings)
  if question && !question.empty?
    if question.scan(/[?？]/u).length >= 2
      warnings << "#{label}: QA question contains multiple question marks; split compound questions into separate atomic cards"
    end
    if SET_ENUM_Q_RE.match?(question)
      warnings << "#{label}: QA question asks for a multi-item set/enumeration; keep unordered sets ≤ 2–3 items, split into atomic cards, or mark skipReviewDeck"
    end
    if COMPOUND_Q_RE.match?(question)
      warnings << "#{label}: QA question asks multiple dimensions at once; consider splitting into single-target atomic cards"
    end
    q_len = clean_prose_len(question)
    if q_len > QA_QUESTION_MAX_CHARS
      warnings << "#{label}: QA question is long (#{q_len} chars > #{QA_QUESTION_MAX_CHARS}); use a concise context tag + single short question while keeping full self-containment on the back"
    end
  end

  main_body = body.gsub(FOOTNOTE_DEF_RE, "")
  bold_spans = main_body.scan(/\*\*([^*\n]+)\*\*/u).flatten
  if bold_spans.length > QA_MAX_BOLD_SPANS
    warnings << "#{label}: QA back has #{bold_spans.length} bold spans (>#{QA_MAX_BOLD_SPANS}); keep bold core recall targets to 1–2 focused points"
  end
  bold_chars = bold_spans.sum { |s| clean_prose_len(s) }
  if bold_chars > QA_MAX_BOLD_CHARS
    warnings << "#{label}: QA back bold core text is long (#{bold_chars} chars > #{QA_MAX_BOLD_CHARS}); keep recalled core minimal while leaving context unbolded"
  end
end

def normalize_for_duplicate(text)
  text.downcase.gsub(/[`*_>#\-\s，。；：、,.!?！？：:；（）()\[\]{}]/u, "")
end

def bigram_similarity(left, right)
  left_pairs = Set.new(left.chars.each_cons(2).map(&:join))
  right_pairs = Set.new(right.chars.each_cons(2).map(&:join))
  return 1.0 if left_pairs.empty? && right_pairs.empty?

  union = left_pairs | right_pairs
  return 1.0 if union.empty?

  (left_pairs & right_pairs).length.fdiv(union.length)
end

def check_common_mechanics(text, label, field_name, issues, warnings, footnote_defs = "")
  if text.match?(/^#\s/u)
    issues << "#{label}: #{field_name} must not contain Markdown heading lines"
  end
  if LABEL_PREFIX_RE.match?(text)
    issues << "#{label}: #{field_name} contains leftover review-template label ('正面：' or '背面：')"
  end
  if PAREN_MATH_RE.match?(text)
    issues << "#{label}: #{field_name} uses '\\(' or '\\)' math delimiters; use '$...$' (inline) or '$$...$$' (display) instead"
  end
  if CLOZE_SYNTAX_RE.match?(text)
    issues << "#{label}: #{field_name} uses unsupported '{{cN::…}}' syntax"
  end
  local_refs = text.scan(PAPER_LOCAL_REF_RE).map(&:strip).uniq
  unless local_refs.empty?
    warnings << "#{label}: #{field_name} contains paper-local numbering reference (#{local_refs.join(', ')}); consider replacing with self-contained formula or description"
  end

  main_text = text.gsub(FOOTNOTE_DEF_RE, "")
  unexplained = []
  main_text.scan(AUTHOR_LOCAL_LABEL_RE) do
    m = Regexp.last_match
    full = m[0].strip
    code = (m[:zh_code] || m[:en_code]).to_s.strip
    explained = if code.match?(/\A[A-Z]\d{1,2}\z/)
                  footnote_defs.match?(/(?<![A-Za-z0-9])#{Regexp.escape(code)}(?![A-Za-z0-9])/)
                else
                  footnote_defs.downcase.include?(full.downcase)
                end
    unexplained << full unless explained || unexplained.include?(full)
  end
  unless unexplained.empty?
    warnings << "#{label}: #{field_name} contains unexplained author-coined local label (#{unexplained.join(', ')}); prefer generic domain phrasing or explain its source in a footnote"
  end

  if field_name == "body"
    if (inv = INVERTED_CAUSE_RE.match(main_text))
      warnings << "#{label}: #{field_name} uses inverted tail-cause phrasing ('#{inv[0]}'); prefer cause-first or claim-first phrasing"
    end

    max_sent_len = 0
    main_text.each_line do |raw_line|
      stripped = raw_line.strip
      next if stripped.empty? || LIST_OR_OPTION_LINE_RE.match?(stripped)

      cleaned = stripped.gsub(/\$\$[^$]*?\$\$|\$[^$\n]+\$|\[\^\d+\]|\*\*/u, "")
      cleaned.split(/[。！？!?]/u).each do |sent|
        slen = sent.strip.length
        max_sent_len = slen if slen > max_sent_len
      end
    end
    if max_sent_len > MAX_PROSE_SENTENCE_CHARS
      warnings << "#{label}: #{field_name} contains a long single prose sentence (#{max_sent_len} chars > #{MAX_PROSE_SENTENCE_CHARS}); consider splitting multi-step causal chains into a claim-first sentence plus numbered steps"
    end
  end
end

def audit_choice(body, index, issues, warnings)
  label = "card[#{index}]"
  lines = body.lines.map(&:strip).reject(&:empty?)
  header = lines.first
  match = CHOICE_HEADER_RE.match(header.to_s)
  unless match
    issues << "#{label}: Choice must start with 'Q: …（**A-D**）' using full-width parentheses"
    return nil
  end

  answers = match[1].split(",")
  found_options = {}
  explanation_found = false
  front_lines = [header]
  lines.drop(1).each do |line|
    if ANSWER_LINE_RE.match?(line)
      issues << "#{label}: Choice must not contain a standalone 'Answer:' line"
      next
    end
    if line.start_with?("解析：")
      explanation_found = !line.delete_prefix("解析：").strip.empty?
      next
    end
    front_lines << line
    option_match = OPTION_RE.match(line)
    next unless option_match

    letter, text = option_match.captures
    issues << "#{label}: empty option #{letter}" if text.strip.empty?
    if OPTION_MARK_RE.match?(text)
      issues << "#{label}: option #{letter} must not contain checkmarks or [x] markers"
    end
    issues << "#{label}: duplicate option #{letter}" if found_options.key?(letter)
    found_options[letter] = text.strip
  end

  unless found_options.keys.sort == %w[A B C D]
    issues << "#{label}: Choice must contain exactly A, B, C and D"
  end
  if answers.uniq.length != answers.length ||
     answers.any? { |letter| !found_options.key?(letter) }
    issues << "#{label}: marked answer repeats or references a missing option"
  end
  issues << "#{label}: Choice needs a non-empty 解析： line" unless explanation_found
  front_len = clean_prose_len(front_lines.join(" "))
  if front_len > CHOICE_MAX_FRONT_CHARS
    warnings << "#{label}: Choice front is long (#{front_len} chars > #{CHOICE_MAX_FRONT_CHARS}); keep stem and options concise or convert to split QA"
  end
  answers.length == 1 ? answers.first : nil
end

def audit_qa_single_body(body, index, issues, warnings)
  label = "card[#{index}]"
  question, answer = split_markdown_blocks(body)
  unless question && answer && !question.empty? && !answer.empty?
    issues << "#{label}: QA needs a question block and an answer block"
    return
  end
  unless question.include?("?") || question.include?("？")
    issues << "#{label}: QA first block does not contain a question mark"
  end
  if !BOLD_RE.match?(answer)
    issues << "#{label}: QA answer has no bold core information"
  elsif WHOLE_BOLD_RE.match?(answer.strip)
    warnings << "#{label}: entire QA answer is wrapped in bold; bold only core phrases"
  end
  check_qa_atomicity(question, answer, label, warnings)
end

def audit_choice_split(body, question, index, issues, warnings)
  label = "card[#{index}]"
  lines = question.lines.map(&:strip).reject(&:empty?)
  header = lines.first
  match = CHOICE_HEADER_RE.match(header.to_s)
  unless match
    issues << "#{label}: split Choice question (front) must start with 'Q: …（**A-D**）' using full-width parentheses"
    return nil
  end

  answers = match[1].split(",")
  found_options = {}
  lines.drop(1).each do |line|
    if EXPLANATION_LINE_RE.match?(line)
      issues << "#{label}: split Choice question (front) must not contain '解析：' (leaks answer on flashcard front)"
      next
    end
    if ANSWER_LINE_RE.match?(line)
      issues << "#{label}: split Choice question (front) must not contain a standalone 'Answer:' line"
      next
    end
    option_match = OPTION_RE.match(line)
    next unless option_match

    letter, text = option_match.captures
    issues << "#{label}: empty option #{letter}" if text.strip.empty?
    if OPTION_MARK_RE.match?(text)
      issues << "#{label}: option #{letter} must not contain checkmarks or [x] markers"
    end
    issues << "#{label}: duplicate option #{letter}" if found_options.key?(letter)
    found_options[letter] = text.strip
  end

  unless found_options.keys.sort == %w[A B C D]
    issues << "#{label}: split Choice question (front) must contain exactly A, B, C and D"
  end
  if answers.uniq.length != answers.length ||
     answers.any? { |letter| !found_options.key?(letter) }
    issues << "#{label}: marked answer repeats or references a missing option"
  end

  if !BOLD_RE.match?(body)
    issues << "#{label}: split Choice back (body) has no bold core information"
  elsif WHOLE_BOLD_RE.match?(body.strip)
    warnings << "#{label}: entire Choice back (body) is wrapped in bold; bold only core phrases"
  end

  body_lines = body.lines.map(&:strip).reject(&:empty?)
  if body.start_with?("Q:") || body_lines.any? { |line| OPTION_RE.match?(line) }
    issues << "#{label}: split Choice back (body) must be a declarative proposition, not a multiple-choice question"
  end

  first_block, second_block = split_markdown_blocks(body)
  if second_block && (first_block.include?("?") || first_block.include?("？"))
    warnings << "#{label}: split Choice back (body) still looks like Q&A; back should be a declarative proposition"
  end

  front_len = clean_prose_len(question)
  if front_len > CHOICE_MAX_FRONT_CHARS
    warnings << "#{label}: Choice front is long (#{front_len} chars > #{CHOICE_MAX_FRONT_CHARS}); keep stem and options concise or convert to split QA"
  end

  answers.length == 1 ? answers.first : nil
end

def audit_qa_split(body, question, index, issues, warnings)
  label = "card[#{index}]"
  if !BOLD_RE.match?(body)
    issues << "#{label}: QA back (body) has no bold core information"
  elsif WHOLE_BOLD_RE.match?(body.strip)
    warnings << "#{label}: entire QA back (body) is wrapped in bold; bold only core phrases"
  end

  first_block, second_block = split_markdown_blocks(body)
  if second_block && (first_block.include?("?") || first_block.include?("？"))
    warnings << "#{label}: QA back (body) still looks like Q&A; back should be a declarative proposition"
  end

  unless FRONT_HINT_RE.match?(question)
    warnings << "#{label}: question contains neither a question mark nor '{{...}}' cloze"
  end
  check_qa_atomicity(question, body, label, warnings)
end

def audit_cloze(body, index, issues, warnings, card_skip_review = false)
  label = "card[#{index}]"
  blanks = body.scan(/\*\*([^*\n]+)\*\*/u).flatten
  if blanks.empty?
    issues << "#{label}: Cloze contains no '**…**' blank"
  elsif blanks.length > 3
    warnings << "#{label}: Cloze has #{blanks.length} bold blanks (>3)"
  end
  return if card_skip_review

  main_text = body.gsub(FOOTNOTE_DEF_RE, "").strip
  main_len = clean_prose_len(main_text)
  if main_len > CLOZE_MAX_MAIN_CHARS
    warnings << "#{label}: Cloze main sentence is long (#{main_len} chars > #{CLOZE_MAX_MAIN_CHARS}); shorten it or route to split QA so the flashcard front stays concise"
  end
  max_blank_len = blanks.map { |b| clean_prose_len(b) }.max.to_i
  if max_blank_len > CLOZE_MAX_BLANK_CHARS
    warnings << "#{label}: Cloze contains a long blank (#{max_blank_len} chars > #{CLOZE_MAX_BLANK_CHARS}); shorten the blank or convert to split QA"
  end
  if FOOTNOTE_DEF_RE.match?(body)
    warnings << "#{label}: Cloze contains footnote definitions that appear on the front; prefer routing footnote-dependent propositions to split QA"
  end
end

normalized_bodies = []
normalized_questions = []

cards.each_with_index do |card, zero_index|
  index = zero_index + 1
  label = "card[#{index}]"
  unless card.is_a?(Hash) && card["body"].is_a?(String)
    issues << "#{label}: body must be a string"
    next
  end

  body = card["body"].strip
  if body.empty?
    issues << "#{label}: body is empty"
    next
  end
  footnote_defs = body.scan(FOOTNOTE_DEF_RE).join("\n")
  check_common_mechanics(body, label, "body", issues, warnings, footnote_defs)

  has_question = false
  question_text = nil
  if card.key?("question") && !card["question"].nil?
    if !card["question"].is_a?(String) || card["question"].strip.empty?
      issues << "#{label}: question must be a non-empty string when provided"
    else
      has_question = true
      question_text = card["question"].strip
      check_common_mechanics(question_text, label, "question", issues, warnings, footnote_defs)
      normalized_questions << [index, normalize_for_duplicate(question_text)]
    end
  end

  if card.key?("imageNoteIds") && !card["imageNoteIds"].nil?
    raw_imgs = card["imageNoteIds"]
    if !raw_imgs.is_a?(Array) || raw_imgs.empty?
      issues << "#{label}: imageNoteIds must be a non-empty array when provided"
    else
      cleaned_imgs = []
      raw_imgs.each do |img_entry|
        if !img_entry.is_a?(String) || img_entry.strip.empty?
          issues << "#{label}: imageNoteIds entries must be non-empty strings"
          next
        end
        cleaned = img_entry.strip.sub(/\Amarginnote4app:\/\/note\//, "").split(/[?#\/]/, 2).first.to_s.strip
        if cleaned.empty?
          issues << "#{label}: invalid imageNoteIds entry '#{img_entry}'"
        else
          cleaned_imgs << cleaned
        end
      end
      if cleaned_imgs.uniq.length != cleaned_imgs.length
        issues << "#{label}: imageNoteIds contains duplicate note IDs"
      end
      image_card_count += 1 if cleaned_imgs.any?
    end
  end

  card_skip_review = false
  if card.key?("skipReviewDeck") && !card["skipReviewDeck"].nil?
    if [true, false].include?(card["skipReviewDeck"])
      card_skip_review = card["skipReviewDeck"] == true
    else
      issues << "#{label}: skipReviewDeck must be a boolean when provided"
    end
  end
  effective_skip_review = skip_review_deck || card_skip_review
  if effective_skip_review
    tree_only_count += 1
  else
    deck_sync_count += 1
  end

  if has_question
    front_sync_count += 1 unless effective_skip_review
    if question_text.start_with?("Q:")
      type_counts["choice"] += 1
      answer = audit_choice_split(body, question_text, index, issues, warnings)
      answer_positions[answer] += 1 if answer
    else
      type_counts["qa"] += 1
      audit_qa_split(body, question_text, index, issues, warnings)
    end
  elsif body.start_with?("Q:")
    type_counts["choice"] += 1
    answer = audit_choice(body, index, issues, warnings)
    answer_positions[answer] += 1 if answer
    unless effective_skip_review
      warnings << "#{label}: single-body Choice without split 'question' will expose '解析：' on the review card front and put multiple-choice syntax into the knowledge tree; prefer split Choice with 'question' (front) and declarative 'body' (back)"
    end
  else
    first_block, = split_markdown_blocks(body)
    if first_block && (first_block.include?("?") || first_block.include?("？"))
      type_counts["qa"] += 1
      audit_qa_single_body(body, index, issues, warnings)
    else
      type_counts["cloze"] += 1
      audit_cloze(body, index, issues, warnings, effective_skip_review)
    end
  end
  normalized_bodies << [index, normalize_for_duplicate(body)]
end

normalized_bodies.combination(2).each do |left, right|
  left_index, left_body = left
  right_index, right_body = right
  if left_body == right_body
    issues << "card[#{left_index}] and card[#{right_index}] are exact duplicates"
    next
  end
  ratio = bigram_similarity(left_body, right_body)
  if ratio >= 0.94
    warnings << format(
      "card[%d] and card[%d] are highly similar (similarity=%.3f)",
      left_index,
      right_index,
      ratio
    )
  end
end

normalized_questions.combination(2).each do |left, right|
  left_index, left_q = left
  right_index, right_q = right
  if left_q == right_q
    issues << "card[#{left_index}] and card[#{right_index}] have exact duplicate questions"
  end
end

if answer_positions.values.sum > 1
  dominant_answer, dominant_count = answer_positions.max_by { |_, count| count }
  if dominant_count == answer_positions.values.sum
    warnings << "all single-answer Choices use position #{dominant_answer}; " \
                "consider the user's presentation preference"
  end
end

top_level_unskipped_fronts = cards.count do |c|
  c.is_a?(Hash) && c["question"].is_a?(String) && !c["question"].strip.empty? && c["skipReviewDeck"] != true
end
if skip_review_deck && top_level_unskipped_fronts.positive?
  issues << "skipReviewDeck cannot be true when cards contain split QA/Choice custom question fronts"
end

result = {
  ok: issues.empty?,
  sourceNoteId: data.is_a?(Hash) ? data["sourceNoteId"] : nil,
  cardCount: cards.length,
  deckSyncCount: deck_sync_count,
  treeOnlyCount: tree_only_count,
  frontSyncCount: front_sync_count,
  imageCardCount: image_card_count,
  typeCounts: type_counts,
  answerPositions: answer_positions,
  issues: issues,
  warnings: warnings
}

puts JSON.pretty_generate(result)
exit(result[:ok] ? 0 : 1)
